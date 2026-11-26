"""`epicstaff-plugin market login|logout|upload|upload-status`: hand a package you built and
signed to a market, App Store Connect style.

The commands call the market's CLI API (`/api/cli/*`) with a developer API token
(`epicstaff_plugin.cli.market_credentials`):

    GET  /api/cli/whoami          who the token belongs to
    POST /api/cli/uploads         multipart: `declared_source` (JSON, optional), `spa_lock`
                                  (optional) and `package`; 202 `{release_id, state, status_url}`
    GET  /api/cli/uploads/<id>    the upload's state, failure, checks and review reasons

How the token is kept to its market:

- only `https://` is spoken, or `http://` to `localhost`/`127.0.0.1` with `--allow-http`;
- every request goes to the stored origin and a fixed path, and the token is attached only when
  the request's origin is that origin;
- a redirect is never followed: it is reported as a refusal;
- cookies are neither kept nor sent, since the market refuses a CLI request that carries one;
- the token is never printed, and `httpx` and `httpcore` log records have it masked.

Text the market answers with (a refusal's message, a plugin id, a state) is shown without its
control characters, so an answer cannot drive the terminal.

Exit codes: 0 accepted (with `--wait`: it reached review or was published), 1 refused, with the
market's code (with `--wait`: it failed or was rejected), 2 usage, 3 accepted but the outcome is
unknown (`--wait` stopped before a decision: the deadline passed, the market stopped answering or
refused the status read, or it reported a state this tool does not know).
"""

import argparse
import contextlib
import getpass
import json
import logging
import os
import re
import sys
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from typing import Any, Self
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from epicstaff_plugin.cli.market_credentials import (
    TOKEN_ENVIRONMENT_VARIABLE,
    CredentialsError,
    MarketToken,
    find_token,
    forget_token,
    market_origin,
    parse_token,
    store_token,
)
from epicstaff_plugin.cli.output import (
    EXIT_INVALID,
    EXIT_OK,
    EXIT_OUTCOME_UNKNOWN,
    UsageError,
    print_problems,
)
from epicstaff_plugin.contracts.market import DeclaredSource
from epicstaff_plugin.package_layout import read_package_file
from epicstaff_plugin.problems import PackageProblemsError
from epicstaff_plugin.signing import (
    InvalidPackageSignatureError,
    SignatureFormatError,
    evaluate_package_signature,
)

WHOAMI_PATH = "/api/cli/whoami"
UPLOADS_PATH = "/api/cli/uploads"
WAIT_STATES = frozenset({"in_review", "published", "failed", "rejected"})
"""States `--wait` stops at: a person or the market decides from there."""
REFUSED_STATES = frozenset({"failed", "rejected"})
PASSING_STATES = frozenset({"verifying", "checking", "approved"})
"""States `--wait` waits through. Any state in neither set stops it: a later market may add one."""
FIRST_POLL_SECONDS = 5.0
MAX_POLL_SECONDS = 30.0
DEFAULT_WAIT_MINUTES = 30
MAX_WAIT_MINUTES = 24 * 60
MAX_UNREACHABLE_READS = 10
_RETRY_AFTER_SECONDS = re.compile(r"^[0-9]{1,9}$")
# The market caps a declared SPA lock at 32 MiB; refusing a larger one here saves the upload.
MAX_SPA_LOCK_BYTES = 32 * 1024 * 1024
MAX_ANSWER_BYTES = 1024 * 1024
MAX_SHOWN_TEXT_LENGTH = 500
DEFAULT_SPA_LOCK = Path("spa") / "package-lock.json"
RELEASE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_TIMEOUT = httpx.Timeout(30.0, read=300.0, write=300.0)
_TOKEN_TEXT = re.compile(r"esm_dt_[A-Za-z0-9_-]+")
_HTTP_LOGGERS = ("httpx", "httpcore", "httpcore.connection", "httpcore.http11", "httpcore.http2")


class MarketError(Exception):
    """The market refused a request, or could not be reached or understood."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status: int | None = None,
        retry_after: str | None = None,
        unreachable: bool = False,
    ):
        self.code = code
        self.status = status
        self.retry_after = retry_after
        self.unreachable = unreachable
        super().__init__(message)

    @property
    def transient(self) -> bool:
        """Whether asking again later may succeed: no answer, or a server error."""
        return self.unreachable or (self.status is not None and self.status >= 500)

    @property
    def retry_after_seconds(self) -> int | None:
        """`Retry-After` when it is a number of seconds; None for a date or nothing."""
        if self.retry_after and _RETRY_AFTER_SECONDS.match(self.retry_after):
            return int(self.retry_after)
        return None


@dataclass(frozen=True)
class WhoAmI:
    login: str
    host: str
    token_label: str
    token_expires_at: str
    market_name: str
    uploads_allowed: bool


@dataclass(frozen=True)
class UploadStatus:
    release_id: str
    plugin_id: str | None
    version: str | None
    state: str
    failure: str | None
    checks: str | None
    review_reasons: tuple[str, ...]
    published_at: str | None


class _TokenMask(logging.Filter):
    """Masks any developer API token in a log record of the HTTP libraries."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if _TOKEN_TEXT.search(message):
            record.msg = _TOKEN_TEXT.sub("esm_dt_<redacted>", message)
            record.args = None
        return True


_TOKEN_MASK = _TokenMask()


def _mask_tokens_in_http_logs() -> None:
    for name in _HTTP_LOGGERS:
        logger = logging.getLogger(name)
        if _TOKEN_MASK not in logger.filters:
            logger.addFilter(_TOKEN_MASK)


class _OriginBoundBearer(httpx.Auth):
    """Sends the token as a bearer token, and only to the origin it was stored for."""

    def __init__(self, origin: str, token: MarketToken):
        self._origin = origin
        self._token = token

    def auth_flow(self, request: httpx.Request) -> Iterator[httpx.Request]:
        # httpx leaves a scheme's default port out of `port`, as the stored origin does.
        url = request.url
        port = "" if url.port is None else f":{url.port}"
        if f"{url.scheme}://{url.host}{port}" != self._origin:
            raise MarketError(f"refusing to send the token anywhere but {self._origin}")
        request.headers["Authorization"] = f"Bearer {self._token.reveal()}"
        yield request


def _create_transport() -> httpx.BaseTransport | None:
    """The transport requests go through; None is httpx's own. Tests put a fake market here."""
    return None


class MarketApi:
    """The market's CLI API at one origin, called with one token."""

    def __init__(self, origin: str, token: MarketToken):
        _mask_tokens_in_http_logs()
        self._origin = origin
        self._client = httpx.Client(
            auth=_OriginBoundBearer(origin, token),
            follow_redirects=False,
            timeout=_TIMEOUT,
            transport=_create_transport(),
            # No cookie is ever stored, so none is sent back.
            cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
            headers={"Accept": "application/json", "User-Agent": "epicstaff-plugin"},
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exception: object) -> None:
        self._client.close()

    @property
    def origin(self) -> str:
        return self._origin

    def status_url(self, release_id: str) -> str:
        return f"{self._origin}{UPLOADS_PATH}/{quote(release_id, safe='')}"

    def whoami(self) -> WhoAmI:
        answer = self._request("GET", WHOAMI_PATH)
        developer, token, market = (
            _object(answer, key) for key in ("developer", "token", "market")
        )
        return WhoAmI(
            login=_text(developer, "login"),
            host=_text(developer, "host"),
            token_label=_text(token, "label"),
            token_expires_at=_text(token, "expires_at"),
            market_name=_text(market, "name"),
            uploads_allowed=answer.get("uploads_allowed") is True,
        )

    def upload(
        self, package: Path, spa_lock: Path | None, declared_source: DeclaredSource | None
    ) -> tuple[str, str]:
        """Upload the package, streamed from disk. Returns the release id and its state."""
        with contextlib.ExitStack() as files:
            parts: list[tuple[str, Any]] = []
            if declared_source is not None:
                declared = json.dumps(declared_source.model_dump(mode="json")).encode("utf-8")
                parts.append(("declared_source", (None, declared, "application/json")))
            if spa_lock is not None:
                lock = files.enter_context(spa_lock.open("rb"))
                parts.append(("spa_lock", ("package-lock.json", lock, "application/json")))
            package_file = files.enter_context(package.open("rb"))
            parts.append(("package", (package.name, package_file, "application/octet-stream")))
            answer = self._request("POST", UPLOADS_PATH, files=parts)
        release_id = _text(answer, "release_id")
        if not RELEASE_ID_PATTERN.match(release_id):
            raise MarketError("the market answered with a release id this tool cannot use")
        return release_id, _text(answer, "state")

    def upload_status(self, release_id: str) -> UploadStatus:
        answer = self._request("GET", f"{UPLOADS_PATH}/{quote(release_id, safe='')}")
        failure = answer.get("failure")
        checks = answer.get("checks")
        review = answer.get("review")
        answered_id = _text(answer, "release_id")
        if not RELEASE_ID_PATTERN.match(answered_id) or answered_id != release_id:
            raise MarketError("the market answered with the status of another release")
        return UploadStatus(
            release_id=answered_id,
            plugin_id=_optional_text(answer, "plugin_id"),
            version=_optional_text(answer, "version"),
            state=_text(answer, "state"),
            failure=_failure_text(failure) if isinstance(failure, dict) else None,
            checks=_checks_text(checks) if isinstance(checks, dict) else None,
            review_reasons=_review_reasons(review) if isinstance(review, dict) else (),
            published_at=_optional_text(answer, "published_at"),
        )

    def _request(self, method: str, path: str, **options: Any) -> dict[str, Any]:
        try:
            with self._client.stream(method, self._origin + path, **options) as response:
                body = _read_capped(response)
        except httpx.HTTPError as error:
            raise MarketError(
                f"cannot reach the market at {self._origin}: "
                f"{_shown(str(error)) or type(error).__name__}",
                unreachable=True,
            ) from None
        if 300 <= response.status_code < 400:
            location = _shown(response.headers.get("location", ""))
            raise MarketError(
                f"the market answered with a redirect{f' to {location}' if location else ''}; "
                "redirects are not followed, so give the market's own address",
                code="redirect",
                status=response.status_code,
            )
        document = _json_object(body)
        if response.is_success:
            if document is None:
                raise MarketError(
                    "the market's answer is not a JSON object", status=response.status_code
                )
            return document
        document = document or {}
        code = document.get("code")
        message = document.get("message")
        raise MarketError(
            _shown(message)
            if isinstance(message, str) and message
            else f"HTTP {response.status_code}",
            code=_shown(code) if isinstance(code, str) and code else f"http_{response.status_code}",
            status=response.status_code,
            retry_after=_shown(response.headers.get("retry-after", "")) or None,
        )


def market_login(market_url: str, *, token_from_stdin: bool, allow_http: bool) -> int:
    origin = _origin(market_url, allow_http)
    if token_from_stdin:
        text = sys.stdin.readline()
    else:
        text = getpass.getpass(f"Developer API token for {origin}: ")
    try:
        token = parse_token(text)
    except ValueError as error:
        raise UsageError(str(error)) from None
    try:
        with MarketApi(origin, token) as api:
            identity = api.whoami()
    except MarketError as error:
        return _refused(error)
    try:
        path = store_token(origin, token)
    except CredentialsError as error:
        raise UsageError(str(error)) from None
    print(
        f"logged in to {_shown(identity.market_name)} at {origin} as "
        f"{_shown(identity.login)} ({_shown(identity.host)})"
    )
    print(f"token: {_shown(identity.token_label)}, expires {_shown(identity.token_expires_at)}")
    print(f"stored in {path}")
    if not identity.uploads_allowed:
        print("note: this market does not accept uploads now")
    if _token_in_environment():
        print(f"note: {TOKEN_ENVIRONMENT_VARIABLE} is set, and is used instead of the stored token")
    return EXIT_OK


def market_logout(market_url: str, *, allow_http: bool) -> int:
    origin = _origin(market_url, allow_http)
    try:
        removed = forget_token(origin)
    except CredentialsError as error:
        raise UsageError(str(error)) from None
    if removed:
        print(f"removed the token stored for {origin}")
        print(
            "It still works until it expires: revoke it in the market's console if it should "
            "stop working now"
        )
    else:
        print(f"no token is stored for {origin}")
    if _token_in_environment():
        print(f"note: {TOKEN_ENVIRONMENT_VARIABLE} is set, and is still used")
    return EXIT_OK


def market_upload(
    package_path: Path,
    market_url: str,
    *,
    spa_lock: Path | None,
    repository: str | None,
    commit: str | None,
    wait: bool,
    allow_http: bool,
    wait_minutes: int = DEFAULT_WAIT_MINUTES,
) -> int:
    origin = _origin(market_url, allow_http)
    if not package_path.is_file():
        raise UsageError(f"{package_path} is not a file")
    try:
        package = read_package_file(package_path)
    except PackageProblemsError as error:
        print("invalid")
        print_problems(error.problems)
        return EXIT_INVALID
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
        print("invalid")
        print(f"reason: {error}")
        return EXIT_INVALID
    declared_source = _declared_source(repository, commit)
    lock = _spa_lock(spa_lock, has_spa=manifest.spa is not None)
    token = _token(origin)

    print(f"package: {manifest.id} {manifest.version}, signed with key {verdict.key_id}")
    if declared_source is not None:
        print(
            "note: the declared source is published in the market's index, shown as declared "
            "by you and not verified"
        )
    try:
        with MarketApi(origin, token) as api:
            release_id, state = api.upload(package_path, lock, declared_source)
            print(
                f"uploaded {manifest.id} {manifest.version}: release {release_id}, state {_shown(state)}"
            )
            print(f"status: {api.status_url(release_id)}")
            if not wait:
                return EXIT_OK
            return _wait(api, release_id, state, wait_minutes)
    except MarketError as error:
        return _refused(error)


def market_upload_status(release_id: str, market_url: str, *, allow_http: bool) -> int:
    origin = _origin(market_url, allow_http)
    if not RELEASE_ID_PATTERN.match(release_id):
        raise UsageError("a release id is 1-64 letters, digits, '_' or '-'")
    token = _token(origin)
    try:
        with MarketApi(origin, token) as api:
            _print_status(api.upload_status(release_id))
    except MarketError as error:
        return _refused(error)
    return EXIT_OK


def _wait(api: MarketApi, release_id: str, state: str, wait_minutes: int) -> int:
    """Poll the upload's status until a person or the market decides: 5 seconds apart, backing
    off to 30, and as long as a `429` asks. The upload was accepted, so anything that ends the
    wait before a decision is exit 3, never a refusal: the deadline, `MAX_UNREACHABLE_READS`
    reads in a row without an answer, a refused status read, or a state this tool does not know.
    """
    deadline = _now() + wait_minutes * 60
    delay = FIRST_POLL_SECONDS
    unreachable_reads = 0
    try:
        while True:
            remaining = deadline - _now()
            if remaining <= 0:
                return _outcome_unknown(
                    api, release_id, f"stopped waiting after {wait_minutes} minutes"
                )
            _pause(min(delay, remaining))
            delay = min(delay * 2, MAX_POLL_SECONDS)
            try:
                status = api.upload_status(release_id)
            except MarketError as error:
                if error.status == 429:
                    asked = error.retry_after_seconds
                    if asked is not None:
                        delay = max(delay, float(asked))
                    print(f"note: the market asks to slow down; asking again in {delay:g} seconds")
                    continue
                if not error.transient:
                    return _outcome_unknown(
                        api, release_id, f"the market refused the status read: {_described(error)}"
                    )
                unreachable_reads += 1
                if unreachable_reads >= MAX_UNREACHABLE_READS:
                    return _outcome_unknown(
                        api,
                        release_id,
                        f"the market did not answer {unreachable_reads} times in a row: {error}",
                    )
                print(f"note: {error}; asking again")
                continue
            unreachable_reads = 0
            if status.state != state:
                state = status.state
                print(f"state: {_shown(state)}")
            if state in WAIT_STATES:
                break
            if state not in PASSING_STATES:
                _print_status(status)
                return _outcome_unknown(
                    api, release_id, f"this tool does not know the state {_shown(state)}"
                )
    except KeyboardInterrupt:
        return _outcome_unknown(api, release_id, "stopped waiting")
    _print_status(status)
    return EXIT_INVALID if state in REFUSED_STATES else EXIT_OK


def _outcome_unknown(api: MarketApi, release_id: str, reason: str) -> int:
    print(f"{reason}; the upload was accepted and goes on")
    allow_http = " --allow-http" if api.origin.startswith("http://") else ""
    print(
        "see where it is with: epicstaff-plugin market upload-status "
        f"{release_id} --market {api.origin}{allow_http}"
    )
    return EXIT_OUTCOME_UNKNOWN


def _now() -> float:
    return time.monotonic()


def wait_minutes(text: str) -> int:
    """argparse type of `--wait-timeout`: whole minutes, 1 to `MAX_WAIT_MINUTES`."""
    try:
        minutes = int(text)
    except ValueError:
        minutes = 0
    if not 1 <= minutes <= MAX_WAIT_MINUTES:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_WAIT_MINUTES}")
    return minutes


def _pause(seconds: float) -> None:
    time.sleep(seconds)


def _print_status(status: UploadStatus) -> None:
    print(f"release: {_shown(status.release_id)}")
    if status.plugin_id is not None:
        print(f"plugin: {_shown(status.plugin_id)} {_shown(status.version or '')}".rstrip())
    print(f"state: {_shown(status.state)}")
    if status.failure is not None:
        print(f"failure: {status.failure}")
    if status.checks is not None:
        print(f"checks: {status.checks}")
    if status.review_reasons:
        print(f"review: {', '.join(status.review_reasons)}")
    if status.published_at is not None:
        print(f"published at: {_shown(status.published_at)}")


def _refused(error: MarketError) -> int:
    print(f"refused: {_described(error)}")
    if error.retry_after_seconds is not None:
        print(f"try again in {error.retry_after_seconds} seconds")
    elif error.retry_after:
        print(f"try again after {error.retry_after}")
    return EXIT_INVALID


def _described(error: MarketError) -> str:
    return f"{error.code}: {error}" if error.code is not None else str(error)


def _origin(market_url: str, allow_http: bool) -> str:
    try:
        return market_origin(market_url, allow_http=allow_http)
    except ValueError as error:
        raise UsageError(f"--market: {error}") from None


def _token(origin: str) -> MarketToken:
    try:
        found = find_token(origin)
    except CredentialsError as error:
        raise UsageError(str(error)) from None
    if found is None:
        raise UsageError(
            f"no token for {origin}: run `epicstaff-plugin market login --market {origin}`, "
            f"or set {TOKEN_ENVIRONMENT_VARIABLE}"
        )
    return found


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


def _spa_lock(given: Path | None, *, has_spa: bool) -> Path | None:
    if given is not None:
        if not given.is_file():
            raise UsageError(f"--spa-lock: {given} is not a file")
        if given.stat().st_size > MAX_SPA_LOCK_BYTES:
            raise UsageError(f"--spa-lock: {given} is larger than the market's 32 MiB cap")
        return given
    if not has_spa:
        return None
    if DEFAULT_SPA_LOCK.is_file():
        print(
            f"note: sending ./{DEFAULT_SPA_LOCK.as_posix()} as the single-page app's declared lock"
        )
        return _spa_lock(DEFAULT_SPA_LOCK, has_spa=True)
    print(
        f"warning: the package has a single-page app but ./{DEFAULT_SPA_LOCK.as_posix()} is "
        "missing; the market blocks an upload without its declared lock (give --spa-lock)"
    )
    return None


def _token_in_environment() -> bool:
    return bool(os.environ.get(TOKEN_ENVIRONMENT_VARIABLE))


def _read_capped(response: httpx.Response) -> bytes:
    body = bytearray()
    for chunk in response.iter_bytes():
        body.extend(chunk)
        if len(body) > MAX_ANSWER_BYTES:
            raise MarketError("the market's answer is too large", status=response.status_code)
    return bytes(body)


def _json_object(body: bytes) -> dict[str, Any] | None:
    try:
        document = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def _object(document: dict[str, Any], key: str) -> dict[str, Any]:
    value = document.get(key)
    if not isinstance(value, dict):
        raise MarketError(f"the market's answer has no {key}")
    return value


def _text(document: dict[str, Any], key: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value:
        raise MarketError(f"the market's answer has no {key}")
    return value


def _optional_text(document: dict[str, Any], key: str) -> str | None:
    value = document.get(key)
    return value if isinstance(value, str) and value else None


def _failure_text(failure: dict[str, Any]) -> str:
    code = _shown(failure.get("code")) or "unknown"
    message = _shown(failure.get("message"))
    return f"{code}: {message}" if message else code


def _checks_text(checks: dict[str, Any]) -> str:
    verdict = _shown(checks.get("verdict")) or "unknown"
    counts = checks.get("counts")
    if not isinstance(counts, dict) or not counts:
        return verdict
    shown = ", ".join(
        f"{_shown(name)} {count}"
        for name, count in counts.items()
        if isinstance(count, int) and not isinstance(count, bool)
    )
    return f"{verdict} ({shown})" if shown else verdict


def _review_reasons(review: dict[str, Any]) -> tuple[str, ...]:
    reasons = review.get("reasons")
    if not isinstance(reasons, list):
        return ()
    return tuple(_shown(reason) for reason in reasons if isinstance(reason, str) and reason)


def _shown(value: Any) -> str:
    """Text from the market as it may be printed: no control characters, a bounded length."""
    if not isinstance(value, str):
        return ""
    printable = "".join(
        character if not unicodedata.category(character).startswith("C") else " "
        for character in value
    ).strip()
    if len(printable) > MAX_SHOWN_TEXT_LENGTH:
        printable = printable[: MAX_SHOWN_TEXT_LENGTH - 1] + "\N{HORIZONTAL ELLIPSIS}"
    return printable
