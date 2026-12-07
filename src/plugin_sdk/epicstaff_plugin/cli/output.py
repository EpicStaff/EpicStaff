"""Exit codes, error codes and the output every command shares.

A command prints its result for a person by default. With `--json`, or with
`EPICSTAFF_PLUGIN_OUTPUT=json` in the environment, it prints exactly one JSON document on
standard output and nothing else:

    {"ok": true, "data": <the command's result>}
    {"ok": false, "error": {"code", "message", "status" | null, "retry_after" | null,
                            "details" | null}, "exit_code": n}

`status` and `retry_after` are set only by a market service command, from the market's answer.
The format never changes on its own: a pipe or a file does not switch to JSON.
"""

import contextlib
import json
import os
import sys
import traceback
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from epicstaff_plugin.problems import Problem

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_USAGE = 2
# `--wait` only (`market dev upload`, a pending action): the wait ended before a decision.
EXIT_OUTCOME_UNKNOWN = 3
# The market service commands (`market login|logout|whoami|account|dev|admin`) only:
# nothing is kept for the market, or it answered 401 (`market login` again).
EXIT_SIGN_IN = 4
# The credential may not do this: a scope, the role, a personal sign-in, two-factor.
EXIT_NOT_PERMITTED = 5
# A person must confirm this at a terminal, or approve the pending action it would make.
EXIT_HUMAN_REQUIRED = 6
# The market could not be reached, failed (5xx), or asked to slow down (429).
EXIT_TRY_LATER = 7

OUTPUT_ENVIRONMENT_VARIABLE = "EPICSTAFF_PLUGIN_OUTPUT"
JSON_OPTION = "--json"
_JSON_OUTPUT = "json"


@dataclass(frozen=True)
class ErrorCode:
    """An `error.code` this tool sets itself, always with the same exit code.

    A code is never renamed or given another exit code; new codes may be added. The market
    service commands also pass on the market's own codes (`scope_missing`, `not_found`, ...),
    whose exit code follows from the market's answer (`market_service.render.exit_code_for`).
    """

    name: str
    exit_code: int
    meaning: str


USAGE = ErrorCode(
    "usage", EXIT_USAGE, "called wrongly: a bad option, a missing or unreadable file or key"
)
FILE_EXISTS = ErrorCode(
    "file_exists", EXIT_USAGE, "the output already exists and is never replaced"
)
PACKAGE_INVALID = ErrorCode(
    "package_invalid", EXIT_INVALID, "the source or package breaks a rule: see details.problems"
)
SIGNATURE_INVALID = ErrorCode(
    "signature_invalid", EXIT_INVALID, "the package's signature does not belong to it"
)
MARKET_INVALID = ErrorCode(
    "market_invalid", EXIT_INVALID, "a market folder or a value for it breaks a rule"
)
START_FAILED = ErrorCode("start_failed", EXIT_INVALID, "`dev` could not start the backend")
INTERRUPTED = ErrorCode(
    "interrupted", EXIT_OUTCOME_UNKNOWN, "stopped (Ctrl-C) before it finished: check what it wrote"
)
INTERNAL_ERROR = ErrorCode(
    "internal_error", EXIT_INVALID, "a fault in this tool: the message names the exception"
)

ERROR_CODES: tuple[ErrorCode, ...] = (
    USAGE,
    FILE_EXISTS,
    PACKAGE_INVALID,
    SIGNATURE_INVALID,
    MARKET_INVALID,
    START_FAILED,
    INTERRUPTED,
    INTERNAL_ERROR,
)
"""The codes of the commands that work on this machine. The codes a market service command sets
itself are listed in the command-line reference, beside these."""

# `data.warnings[].code`: what did not stop the command but needs a look. Stable as error codes.
# `validate`
SPA_NOT_CHECKED = "spa_not_checked"
SDK_NOT_PINNED = "sdk_not_pinned"
# `pack`
SPA_LOCK_MISSING = "spa_lock_missing"
# `dev`
SOURCE_VERSION_DIFFERS = "source_version_differs"
PUBLIC_PATHS_DIFFER = "public_paths_differ"
ROW_LEVEL_SECURITY_NOT_FORCED = "row_level_security_not_forced"
LOCK_DIFFERS = "lock_differs"
API_NOT_ON_THIS_MACHINE = "api_not_on_this_machine"
RUNTIME_FILE_NOT_IGNORED = "runtime_file_not_ignored"
RUNTIME_FILE_READABLE_BY_OTHERS = "runtime_file_readable_by_others"
DOCKER_BRIDGE_HOST = "docker_bridge_host"


def json_output_requested(json_option: bool = False) -> bool:
    """Whether the command prints the JSON document: `--json`, or the environment variable."""
    value = os.environ.get(OUTPUT_ENVIRONMENT_VARIABLE, "")
    return json_option or value.strip().lower() == _JSON_OUTPUT


def add_json_option(parser: Any) -> None:
    """The `--json` option every command takes."""
    parser.add_argument(
        JSON_OPTION,
        action="store_true",
        help='print one JSON document: {"ok": true, "data": ...} or {"ok": false, "error": ...} '
        f"(also {OUTPUT_ENVIRONMENT_VARIABLE}=json)",
    )


def problem_data(problem: Problem) -> dict[str, str]:
    """A problem in a JSON document."""
    return {"loc": problem.loc, "code": problem.code, "message": problem.message}


class UsageError(Exception):
    """The command was called wrongly: a missing file, an existing output, a bad key.

    `problems` are what a person reads before the error: the files that made it wrong.
    """

    def __init__(
        self,
        message: str,
        *,
        error_code: ErrorCode = USAGE,
        problems: Iterable[Problem] = (),
    ):
        self.error_code = error_code
        self.problems = tuple(problems)
        super().__init__(message)

    def command_error(self) -> "CommandError":
        details = {"problems": [problem_data(problem) for problem in self.problems]}
        return CommandError(
            str(self),
            code=self.error_code.name,
            exit_code=self.error_code.exit_code,
            details=details if self.problems else None,
        )

    def print_for_person(self) -> None:
        print_problems(self.problems)
        print_error(str(self))


class CommandError(Exception):
    """A command ended without its result: the market refused, or something stood in the way."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        exit_code: int,
        status: int | None = None,
        retry_after: str | None = None,
        details: Any = None,
    ):
        self.code = code
        self.exit_code = exit_code
        self.status = status
        self.retry_after = retry_after
        self.details = details
        super().__init__(message)

    def envelope(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": str(self),
                "status": self.status,
                "retry_after": self.retry_after,
                "details": self.details,
            },
            "exit_code": self.exit_code,
        }

    def print_for_person(self) -> None:
        print(f"epicstaff-plugin: {self.code}: {self}", file=sys.stderr)
        if self.retry_after:
            unit = " seconds" if self.retry_after.isdigit() else ""
            print(f"try again after {self.retry_after}{unit}", file=sys.stderr)
        command = self.details.get("command") if isinstance(self.details, dict) else None
        if isinstance(command, str):
            print(f"a person runs: {command}", file=sys.stderr)


class RefusedError(CommandError):
    """A command that works on this machine found something wrong (exit 1).

    A person reads `heading`, then `lines`, then one `loc: message` line per problem, on standard
    output; with none of them, the message as an error on standard error. `silent`: a person
    has read why already (a server's own log), so nothing more is printed for them.
    """

    def __init__(
        self,
        message: str,
        error_code: ErrorCode,
        *,
        problems: Iterable[Problem] = (),
        heading: str | None = None,
        lines: Iterable[str] = (),
        details: dict[str, Any] | None = None,
        silent: bool = False,
    ):
        self.problems = tuple(problems)
        self.silent = silent
        self.heading = heading
        self.lines = tuple(lines)
        data = dict(details or {})
        if self.problems:
            data["problems"] = [problem_data(problem) for problem in self.problems]
        super().__init__(
            message,
            code=error_code.name,
            exit_code=error_code.exit_code,
            details=data or None,
        )

    def print_for_person(self) -> None:
        if self.silent:
            return
        if self.heading is not None:
            print(self.heading)
        for line in self.lines:
            print(line)
        print_problems(self.problems)
        if self.heading is None and not self.lines and not self.problems:
            print_error(str(self))


class Output:
    """Where a command's result and notes go, for a person or, with `--json`, a program."""

    def __init__(self, *, json_mode: bool):
        self.json_mode = json_mode
        self.warnings: list[dict[str, str]] = []

    def note(self, message: str) -> None:
        """A line for a person, on standard error: never part of the result."""
        print(message, file=sys.stderr)

    def line(self, message: str = "") -> None:
        """A line of the result for a person; nothing with `--json`."""
        if not self.json_mode:
            print(message)

    def warn(self, code: str, message: str, *, label: str | None = "warning") -> None:
        """What did not stop the command: a `<label>: <message>` line for a person (the message
        alone without a label), an entry of `data.warnings` (or of a failure's
        `details.warnings`) with `--json`."""
        if self.json_mode:
            self.warnings.append({"code": code, "message": message})
        else:
            print(f"{label}: {message}" if label else message)

    @contextlib.contextmanager
    def standard_output_reserved(self) -> Iterator[None]:
        """With `--json`, send to standard error whatever would reach standard output in the
        block: a stray print, a library, a child process such as pip or a reloading server.
        Standard output then carries the JSON document alone, printed after the block."""
        if not self.json_mode:
            yield
            return
        with contextlib.ExitStack() as stack:
            stack.enter_context(_descriptor_redirected())
            stack.enter_context(contextlib.redirect_stdout(sys.stderr))
            yield

    def success(self, data: Any, *, human: Callable[[Any], None] | None = None) -> None:
        """Print the result: the envelope with `--json`, else `human(data)` when given (a
        command that printed its lines as it went gives none)."""
        if self.json_mode:
            print_json({"ok": True, "data": data})
        elif human is not None:
            human(data)

    def failure(self, error: CommandError) -> int:
        if self.json_mode:
            print_json(error.envelope())
        else:
            error.print_for_person()
        return error.exit_code


def run_command(handler: Callable[[Output], Any], *, json_mode: bool) -> int:
    """Run a command that works on this machine and return its exit code.

    `handler` prints its lines for a person through the `Output` as it goes and returns its
    result, the `data` of the JSON document; it raises `UsageError` or `CommandError` instead.
    The warnings it gave are part of a failure's `details` too.

    With `--json` every way it can end is the one document: Ctrl-C is `interrupted` and any
    other exception `internal_error`, whose traceback a person still reads on standard error.
    """
    output = Output(json_mode=json_mode)
    try:
        with output.standard_output_reserved():
            data = handler(output)
    except UsageError as error:
        if not output.json_mode:
            error.print_for_person()
            return error.error_code.exit_code
        return output.failure(_with_warnings(error.command_error(), output.warnings))
    except CommandError as error:
        return output.failure(_with_warnings(error, output.warnings))
    except KeyboardInterrupt:
        stopped = CommandError("stopped", code=INTERRUPTED.name, exit_code=INTERRUPTED.exit_code)
        return output.failure(_with_warnings(stopped, output.warnings))
    # The last resort that keeps the one document.
    except Exception as error:
        if not output.json_mode:
            traceback.print_exc()
            return INTERNAL_ERROR.exit_code
        fault = CommandError(
            f"{type(error).__name__}: {error}",
            code=INTERNAL_ERROR.name,
            exit_code=INTERNAL_ERROR.exit_code,
        )
        return output.failure(_with_warnings(fault, output.warnings))
    output.success(data)
    return EXIT_OK


def print_problems(problems: Iterable[Problem]) -> None:
    for problem in problems:
        print(f"{problem.loc}: {problem.message}")


def print_error(message: str) -> None:
    print(f"epicstaff-plugin: error: {message}", file=sys.stderr)


def print_json(document: dict[str, Any]) -> None:
    # ensure_ascii: a control or bidirectional character from a package, a file or the market is
    # escaped, never printed as is.
    print(json.dumps(document, ensure_ascii=True, indent=2))


def usage_envelope(message: str, usage: str) -> dict[str, Any]:
    """The document of a command line the parser refused."""
    return CommandError(
        message, code=USAGE.name, exit_code=USAGE.exit_code, details={"usage": usage}
    ).envelope()


def _with_warnings(error: CommandError, warnings: list[dict[str, str]]) -> CommandError:
    if warnings and (error.details is None or isinstance(error.details, dict)):
        error.details = {**(error.details or {}), "warnings": warnings}
    return error


@contextlib.contextmanager
def _descriptor_redirected() -> Iterator[None]:
    """Point file descriptor 1 at standard error, the one a child process inherits."""
    saved: int | None = None
    try:
        sys.stdout.flush()
        saved = os.dup(1)
    except (OSError, ValueError):
        # No standard output to protect (closed, or not a file): nothing can reach it. The block
        # runs outside this handler, so its own errors are not chained to this one.
        pass
    if saved is None:
        yield
        return
    try:
        os.dup2(2, 1)
        yield
    finally:
        with contextlib.suppress(OSError, ValueError):
            sys.stdout.flush()
        os.dup2(saved, 1)
        os.close(saved)
