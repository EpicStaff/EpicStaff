"""`market dev upload` and `market dev builds status`: hand a package you built and signed to a
market, App Store Connect style.

An upload becomes a build of its version: the market verifies its signature and runs its
checks, and a build that passed is `ready`, for a version to choose (`market dev versions create
<plugin> <version> --build <id>`, then `versions submit`). The single-page app's lock
travels inside the signed package (`locks/spa/package-lock.json`, written by
`epicstaff-plugin pack`), so the signature covers it.

    POST /api/cli/uploads         multipart: `declared_source` (JSON, optional) and `package`;
                                  202 `{release_id, state, status_url}`
    GET  /api/cli/uploads/<id>    the upload's state, failure, checks and review reasons

`--wait` polls the status until a person or the market decides. The upload was accepted, so
anything that ends the wait before a decision is exit 3, never a refusal. A decided build ends
with its verdict (`verdict.py`), which reads the build's detail once for the check policy and
the findings per check.

On an interactive terminal the upload shows a byte bar and `--wait` one timeline line of the
build's steps (`progress.py`); with `--no-input`, a pipe or `TERM=dumb` the lines are plain. With
`--json` the same progress is events on standard error: `upload_started`, `upload_progress`,
`uploaded`, then with `--wait` `build_state` at each change and `build_verdict` or `wait_stopped`.
"""

import contextlib
import json
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from epicstaff_plugin.cli.market_service import progress
from epicstaff_plugin.cli.market_service.call import (
    FIRST_POLL_SECONDS,
    MAX_POLL_SECONDS,
    MAX_UNREACHABLE_READS,
    Call,
    Done,
)
from epicstaff_plugin.cli.market_service.client import MarketError, segment
from epicstaff_plugin.cli.market_service.progress import LiveTerminal, StatusDisplay
from epicstaff_plugin.cli.market_service.render import shown
from epicstaff_plugin.cli.market_service.verdict import ready_command, verdict_lines
from epicstaff_plugin.cli.output import (
    EXIT_INVALID,
    EXIT_OK,
    EXIT_OUTCOME_UNKNOWN,
    UsageError,
    print_problems,
)
from epicstaff_plugin.contracts.market import DeclaredSource
from epicstaff_plugin.package_layout import SPA_LOCK_PATH, read_package_file
from epicstaff_plugin.problems import PackageProblemsError
from epicstaff_plugin.signing import (
    InvalidPackageSignatureError,
    SignatureFormatError,
    evaluate_package_signature,
)

UPLOADS_PATH = "/uploads"
RELEASE_DETAIL_PATH = "/developer/releases"
WAIT_STATES = frozenset({"ready", "in_review", "published", "failed", "rejected"})
"""States `--wait` stops at: the developer, a person or the market decides from there."""
REFUSED_STATES = frozenset({"failed", "rejected"})
PASSING_STATES = frozenset({"verifying", "checking", "approved"})
"""States `--wait` waits through. Any state in neither set stops it: a later market may add one."""
RELEASE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def release_id(text: str) -> str:
    if not RELEASE_ID_PATTERN.match(text):
        raise UsageError("a release id is 1-64 letters, digits, '_' or '-'")
    return text


def upload(call: Call) -> Any:
    arguments = call.arguments
    package_path: Path = arguments.package
    if not package_path.is_file():
        raise UsageError(f"{package_path} is not a file")
    try:
        package = read_package_file(package_path)
    except PackageProblemsError as error:
        problems = [{"loc": problem.loc, "message": problem.message} for problem in error.problems]
        if not call.output.json_mode:
            print_problems(str(package_path), error.problems)
        raise Done(
            {"problems": problems},
            EXIT_INVALID,
            printed=not call.output.json_mode,
            code="package_invalid",
            message="invalid",
        ) from None
    manifest = package.manifest
    if package.signature is None:
        raise UsageError(
            f"{package_path} is not signed; sign it first: "
            f"epicstaff-plugin sign {package_path} --key <secret key>"
        )
    try:
        verdict = evaluate_package_signature(
            package.contents, manifest.id, manifest.version, package.signature, []
        )
    except (InvalidPackageSignatureError, SignatureFormatError) as error:
        call.output.line(call.output.style.failed(f"the signature does not belong to it: {error}"))
        raise Done(
            {"reason": str(error)},
            EXIT_INVALID,
            printed=not call.output.json_mode,
            code="signature_invalid",
            message=str(error),
        ) from None
    declared_source = _declared_source(arguments.repository, arguments.commit)
    terminal = progress.live_terminal(
        sys.stderr,
        machine_output=call.output.json_mode or getattr(arguments, "no_input", False),
    )

    call.output.note(f"package: {manifest.id} {manifest.version}, signed with key {verdict.key_id}")
    if manifest.spa is not None and not any(file.path == SPA_LOCK_PATH for file in package.files):
        call.output.note(
            f"warning: the package has a single-page app but no {SPA_LOCK_PATH}; the market "
            "blocks an SPA without its lock (pack it again with --spa-lock)"
        )
    if declared_source is not None:
        call.output.note(
            "note: the declared source is published in the market's index, shown as declared "
            "by you and not verified"
        )
    with contextlib.ExitStack() as files:
        parts: list[tuple[str, Any]] = []
        if declared_source is not None:
            declared = json.dumps(declared_source.model_dump(mode="json")).encode("utf-8")
            parts.append(("declared_source", (None, declared, "application/json")))
        package_file: Any = files.enter_context(package_path.open("rb"))
        size = package_path.stat().st_size
        shown_progress: progress.UploadProgress | progress.UploadEvents | None = None
        if terminal is not None:
            shown_progress = progress.UploadProgress(terminal, size)
        elif call.output.json_mode:
            call.output.emit("upload_started", file=str(package_path), size=size)
            shown_progress = progress.UploadEvents(call.output.emit, size, clock=time.monotonic)
        if shown_progress is not None:
            package_file = files.enter_context(shown_progress).reader(package_file)
        parts.append(("package", (package_path.name, package_file, "application/octet-stream")))
        answer = call.client.upload_multipart(UPLOADS_PATH, parts).data
    identifier = answer.get("release_id") if isinstance(answer, dict) else None
    if not isinstance(identifier, str) or not RELEASE_ID_PATTERN.match(identifier):
        raise MarketError(
            "the market answered with a release id this tool cannot use", code="answer_invalid"
        )
    state = shown(answer.get("state"))
    status_url = call.client.url(f"{UPLOADS_PATH}/{segment(identifier)}")
    if call.output.json_mode:
        # The market's value as it answered: an event is JSON, escaped, never a terminal's text.
        call.output.emit(
            "uploaded", release_id=identifier, state=answer.get("state"), status_url=status_url
        )
    else:
        call.output.note(
            f"uploaded {manifest.id} {manifest.version}: release {identifier}, state {state}"
        )
        call.output.note(f"status: {status_url}")
    if not arguments.wait:
        call.output.hint(market_command(call, f"market dev builds status {identifier}"))
        return answer
    return _wait(call, identifier, state, arguments.wait_timeout, terminal)


def status(call: Call) -> Any:
    identifier = release_id(call.arguments.release_id)
    answer = _status(call, identifier)
    _print_status(call, answer)
    if answer.get("state") == "ready":
        call.output.hint(market_command(call, ready_command(answer)))
    raise Done(answer, EXIT_OK, printed=not call.output.json_mode)


def _status(call: Call, identifier: str) -> dict[str, Any]:
    answer = call.get(f"{UPLOADS_PATH}/{segment(identifier)}")
    if not isinstance(answer, dict) or answer.get("release_id") != identifier:
        raise MarketError(
            "the market answered with the status of another release", code="answer_invalid"
        )
    return answer


@dataclass(frozen=True)
class _Waited:
    answer: dict[str, Any]
    state: str
    stopped: str | None = None
    """Why the wait ended before a decision; None when the market decided."""
    unknown_state: bool = False


def _wait(
    call: Call, identifier: str, state: str, minutes: int, terminal: LiveTerminal | None
) -> Any:
    with progress.status_display(
        terminal, state, call.output.note, release_id=identifier, emit=call.output.emit
    ) as display:
        waited = _follow(call, identifier, state, minutes, display)
    answer, state = waited.answer, waited.state
    if waited.stopped is not None:
        if call.output.json_mode:
            call.output.emit("wait_stopped", reason=waited.stopped)
        if waited.unknown_state:
            _print_status(call, answer)
        _outcome_unknown(call, identifier, answer, waited.stopped)
    if call.output.json_mode:
        call.output.emit("build_verdict", release_id=identifier, state=state)
    _print_status(call, answer)
    _print_verdict(call, identifier, answer, terminal)
    if state in REFUSED_STATES:
        raise Done(
            answer,
            EXIT_INVALID,
            printed=not call.output.json_mode,
            code=f"build_{state}",
            message=f"the build is {state}",
        )
    raise Done(answer, EXIT_OK, printed=not call.output.json_mode)


def _follow(
    call: Call, identifier: str, state: str, minutes: int, display: StatusDisplay
) -> _Waited:
    """Poll every 5 seconds, backing off to 30, and as long as a `429` asks."""
    deadline = time.monotonic() + minutes * 60
    delay = FIRST_POLL_SECONDS
    unreachable_reads = 0
    answer: dict[str, Any] = {"release_id": identifier, "state": state}

    def stopped(reason: str, *, unknown_state: bool = False) -> _Waited:
        display.stopped()
        return _Waited(answer, state, reason, unknown_state)

    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return stopped(f"stopped waiting after {minutes} minutes")
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, MAX_POLL_SECONDS)
            try:
                answer = _status(call, identifier)
            except MarketError as error:
                if error.status == 429:
                    if error.retry_after_seconds is not None:
                        delay = max(delay, float(error.retry_after_seconds))
                    display.note(
                        f"note: the market asks to slow down; asking again in {delay:g} seconds"
                    )
                    continue
                if not error.transient:
                    return stopped(f"the market refused the status read: {error.code}: {error}")
                unreachable_reads += 1
                if unreachable_reads >= MAX_UNREACHABLE_READS:
                    return stopped(
                        f"the market did not answer {unreachable_reads} times in a row: {error}"
                    )
                display.note(f"note: {error}; asking again")
                continue
            unreachable_reads = 0
            current = shown(answer.get("state"))
            if current != state:
                state = current
                failure = answer.get("failure")
                display.changed(
                    state, shown(failure.get("code")) if isinstance(failure, dict) else None
                )
            if state in WAIT_STATES:
                return _Waited(answer, state)
            if state not in PASSING_STATES:
                return stopped(f"this tool does not know the state {state}", unknown_state=True)
    except KeyboardInterrupt:
        return stopped("stopped waiting")


def _print_verdict(
    call: Call, identifier: str, answer: dict[str, Any], terminal: LiveTerminal | None
) -> None:
    """The decided build's verdict, after the status lines, on standard error; never with
    `--json`. The build's detail is read once for it; without it the verdict is shorter."""
    if call.output.json_mode:
        return
    try:
        release: Any = call.get(f"{RELEASE_DETAIL_PATH}/{segment(identifier)}")
    except MarketError:
        release = None
    symbols = terminal.symbols if terminal is not None else progress.symbols_for(sys.stderr)
    color = terminal is not None and terminal.color
    for segments in verdict_lines(answer, release, call.origin, symbols):
        call.output.note(progress.colored(segments, color=color))


def market_command(call: Call, command: str) -> str:
    """`epicstaff-plugin <command>` for the market this call talks to."""
    return f"epicstaff-plugin {command} --market {call.origin}"


def _outcome_unknown(call: Call, identifier: str, answer: dict[str, Any], reason: str) -> None:
    call.output.note(f"{reason}; the upload was accepted and goes on")
    call.output.note(
        f"see where it is with: {market_command(call, f'market dev builds status {identifier}')}"
    )
    raise Done(
        answer,
        EXIT_OUTCOME_UNKNOWN,
        code="outcome_unknown",
        message=f"{reason}; the upload goes on",
    )


def _print_status(call: Call, answer: dict[str, Any]) -> None:
    line = call.output.line
    line(f"release: {shown(answer.get('release_id'))}")
    plugin = shown(answer.get("plugin_id"))
    if plugin:
        number = answer.get("number")
        build = f" ({number})" if isinstance(number, int) and not isinstance(number, bool) else ""
        line(f"plugin: {plugin} {shown(answer.get('version'))}{build}".rstrip())
    state = shown(answer.get("state"))
    line(f"state: {state}")
    failure = answer.get("failure")
    if isinstance(failure, dict):
        code = shown(failure.get("code")) or "unknown"
        message = shown(failure.get("message"))
        line(f"failure: {code}: {message}" if message else f"failure: {code}")
    checks = answer.get("checks")
    if isinstance(checks, dict):
        line(f"checks: {_checks_text(checks)}")
    review = answer.get("review")
    reasons = review.get("reasons") if isinstance(review, dict) else None
    if isinstance(reasons, list) and reasons:
        line(f"review: {', '.join(shown(reason) for reason in reasons if isinstance(reason, str))}")
    published_at = shown(answer.get("published_at"))
    if published_at:
        line(f"published at: {published_at}")


def _checks_text(checks: dict[str, Any]) -> str:
    verdict = shown(checks.get("verdict")) or "unknown"
    counts = checks.get("counts")
    if not isinstance(counts, dict) or not counts:
        return verdict
    shown_counts = ", ".join(
        f"{shown(name)} {count}"
        for name, count in counts.items()
        if isinstance(count, int) and not isinstance(count, bool)
    )
    return f"{verdict} ({shown_counts})" if shown_counts else verdict


def _declared_source(repository: str | None, commit: str | None) -> DeclaredSource | None:
    if repository is None and commit is None:
        return None
    if repository is None or commit is None:
        raise UsageError("a declared source needs both --repository and --commit")
    try:
        return DeclaredSource.model_validate({"repository": repository, "commit": commit})
    except ValidationError as error:
        problems = "; ".join(
            f"--{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}"
            for problem in error.errors()
        )
        raise UsageError(problems) from None
