"""Reading a release, the same for a developer's build and an administrator's review: detail,
build log, findings, permission diff, and the package's files, one file and the diff.

`prefix` is `/developer/releases` (a developer's own builds) or `/releases` (the market's).
Package views read files as data and never run anything; a file is written only where `--out`
says, and never over an existing file without `--force`.
"""

import argparse
import os
import secrets
import time
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.market_service import columns
from epicstaff_plugin.cli.market_service.call import Call, Done, leaf
from epicstaff_plugin.cli.market_service.client import segment
from epicstaff_plugin.cli.market_service.render import shown, shown_text
from epicstaff_plugin.cli.market_service.uploads import market_command
from epicstaff_plugin.cli.output import EXIT_OK, UsageError

FINDING_KINDS = (
    "secrets",
    "static_analysis",
    "vulnerable_dependencies",
    "licences",
    "hidden_code",
    "lockfiles",
)
LOG_POLL_SECONDS = 3.0
MAX_LOG_LINES_PER_READ = 1000


def register(group: argparse._SubParsersAction, prefix: str, noun: str) -> None:
    """Add `show`, `log`, `findings`, `permissions`, `files`, `file` and `diff` to `group`."""

    def release_argument(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
        parser.add_argument("release_id", metavar="ID", help=f"the {noun}'s release id")
        parser.set_defaults(release_prefix=prefix)
        return parser

    release_argument(leaf(group, "show", f"show a {noun}: state, checks, review", show))
    log = release_argument(leaf(group, "log", f"print a {noun}'s build log", build_log))
    log.add_argument(
        "--follow", action="store_true", help="keep reading until the build log is finished"
    )
    findings_command = release_argument(
        leaf(
            group,
            "findings",
            f"list the findings of a {noun}'s checks",
            findings,
            paged=True,
            columns=columns.FINDINGS,
        )
    )
    findings_command.add_argument("--kind", choices=FINDING_KINDS, help="one check's findings")
    findings_command.add_argument(
        "--blocking", action="store_true", help="only the findings that block the release"
    )
    release_argument(
        leaf(
            group,
            "permissions",
            f"show what a {noun} asks for, against the published version",
            permission_diff,
        )
    )
    release_argument(leaf(group, "files", f"list the files of a {noun}'s package", files))
    file_command = release_argument(
        leaf(group, "file", f"print one text file of a {noun}'s package, or save it", file)
    )
    file_command.add_argument("path", metavar="PATH", help="the file's path in the package")
    add_out_options(file_command, required=False)
    release_argument(
        leaf(group, "diff", f"show what changed in a {noun}'s package since the baseline", diff)
    )


def add_out_options(parser: argparse.ArgumentParser, *, required: bool) -> None:
    parser.add_argument(
        "--out",
        type=Path,
        required=required,
        metavar="FILE",
        help="the file to write; never the market's file name",
    )
    parser.add_argument("--force", action="store_true", help="replace --out if it exists")


def _path(call: Call, suffix: str = "") -> str:
    return f"{call.arguments.release_prefix}/{segment(call.arguments.release_id)}{suffix}"


ADMIN_RELEASES = "/releases"
IN_REVIEW = frozenset({"awaiting_review", "in_review"})
"""A release waiting for a reviewer's decision, as the market names its state."""


def show(call: Call) -> Any:
    """A release. For a reviewer (`market admin releases show`), the command that decides the
    submission shown, with its number: `Next:` for a person, a `note` event with `--json`."""
    answer = call.get(_path(call))
    if call.arguments.release_prefix == ADMIN_RELEASES:
        command = decision_command(call.arguments.release_id, answer)
        if command is not None:
            command = market_command(call, command)
            if call.output.json_mode:
                call.output.note(f"next: {command}")
            else:
                call.output.hint(command)
    return answer


def decision_command(release: str, answer: Any) -> str | None:
    """`market admin releases approve <id> --submission <n>` for the submission in review, as the
    release shows it; without the flag for a release with no submission (from a repository, or a
    market older than numbered submissions). None when nothing is in review to decide."""
    if not isinstance(answer, dict) or answer.get("state") not in IN_REVIEW:
        return None
    command = f"market admin releases approve {release}"
    submission = answer.get("submission")
    if not isinstance(submission, dict):
        return command
    number = submission.get("number")
    if not isinstance(number, int) or isinstance(number, bool):
        return command
    if submission.get("withdrawn_at"):
        return None
    return f"{command} --submission {number}"


def findings(call: Call) -> Any:
    arguments = call.arguments
    return call.list(
        _path(call, "/findings"),
        {"kind": arguments.kind, "blocking": "true" if arguments.blocking else None},
    )


def permission_diff(call: Call) -> Any:
    return call.get(_path(call, "/permission-diff"))


def files(call: Call) -> Any:
    return call.get(_path(call, "/package/files"))


def diff(call: Call) -> Any:
    return call.get(_path(call, "/package/diff"))


def file(call: Call) -> Any:
    answer = call.get(_path(call, "/package/file"), {"path": call.arguments.path})
    text = answer.get("text") if isinstance(answer, dict) else None
    out: Path | None = call.arguments.out
    if out is not None:
        if not isinstance(text, str):
            raise UsageError("the market shows no text for this file, so there is nothing to save")
        write_new_file(out, text.encode("utf-8"), force=call.arguments.force)
        call.output.note(f"wrote {out}")
        return {key: value for key, value in answer.items() if key != "text"} | {"out": str(out)}
    if call.output.json_mode:
        return answer
    if not isinstance(text, str):
        call.output.note("the market shows no text for this file (binary or too large)")
    else:
        print(shown_text(text), end="" if text.endswith("\n") else "\n")
    if isinstance(answer, dict) and answer.get("truncated") is True:
        call.output.note("note: the market cut the file short")
    raise Done(answer, EXIT_OK, printed=True)


def build_log(call: Call) -> Any:
    path = _path(call, "/build-log")
    after = 0
    lines: list[Any] = []
    while True:
        answer = call.get(path, {"after": str(after), "limit": str(MAX_LOG_LINES_PER_READ)})
        if not isinstance(answer, dict):
            return answer
        read = answer.get("lines") if isinstance(answer.get("lines"), list) else []
        lines.extend(read)
        if not call.output.json_mode:
            for line in read:
                text = line.get("text") if isinstance(line, dict) else None
                call.output.line(shown(text) if isinstance(text, str) else "")
        next_after = answer.get("next_after")
        finished = answer.get("finished") is True
        if isinstance(next_after, int) and next_after > after:
            after = next_after
            if read:
                continue
        if finished or not call.arguments.follow:
            data = {
                "lines": lines,
                "next_after": after,
                "finished": finished,
                "truncated": answer.get("truncated"),
            }
            raise Done(data, EXIT_OK, printed=not call.output.json_mode)
        time.sleep(LOG_POLL_SECONDS)


def write_new_file(out: Path, data: bytes, *, force: bool) -> None:
    """Write `data` to `out` through a temporary file; never over an existing file without
    `force`."""
    if out.is_dir():
        raise UsageError(f"{out} is a directory: give a file name")
    if out.exists() and not force:
        raise UsageError(f"{out} exists; give another --out, or --force to replace it")
    temporary = out.parent / f".{out.name}.{secrets.token_hex(4)}.part"
    try:
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        if force:
            os.replace(temporary, out)
        elif os.name == "nt":
            os.rename(temporary, out)
        else:
            os.link(temporary, out)
    except FileExistsError:
        raise UsageError(f"{out} exists; give --force to replace it") from None
    except OSError as error:
        raise UsageError(f"cannot write {out}: {error.strerror}") from None
    finally:
        temporary.unlink(missing_ok=True)
