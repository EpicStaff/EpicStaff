"""What every market service command shares: its options, its market and credential, how it
sends a request, and what a human-only action does with each kind of credential.

A command is a function `(Call) -> Any`: it returns the market's JSON, which `run` prints (the
`--json` envelope or lines for a person) and ends with exit 0, or it raises a `CommandError`
with its exit code.

Human-only actions (an admin's decisions; a developer's listed switch and deprecations):

- with a CLI session, an admin decision asks the person for their password and a two-factor
  code at the terminal and sends them as `confirm`; with no terminal or `--no-input` it exits 6;
- with a token holding `area:request`, the market keeps the action as a *pending action* for the
  token's owner to approve (202). The command prints it and exits 0, or with `--wait` follows it:
  0 approved and done, 1 rejected, failed, cancelled or expired, 3 still pending at the timeout;
- with a token without it, the market answers `human_decision_required`: exit 6.

Two things only the terminal UI sets, on the parsed arguments (`cli.invoke`), never an option:

- `return_view`: the view (`views`) every write of the command asks the market to answer with,
  sent only to a market known to serve views. Whatever a write answers, `views.written` keeps the
  view cache true.
- `reads`: `KEPT` keeps the command's reads in the view cache, `FRESH` reads them again and keeps
  them; without it a read is never kept.
"""

import argparse
import builtins
import time
from collections.abc import Callable
from typing import Any, BinaryIO
from urllib.parse import urlencode

from epicstaff_store.cli import prompts
from epicstaff_store.cli.command_info import MARKET_ANSWER, NEVER, SOMETIMES, describe_as
from epicstaff_store.cli.market_service import tls, views
from epicstaff_store.cli.market_service.client import Answer, MarketClient, MarketError, segment
from epicstaff_store.cli.market_service.columns import Column
from epicstaff_store.cli.market_service.confirm import Terminal
from epicstaff_store.cli.market_service.profiles import (
    TOKEN_ENVIRONMENT_VARIABLE,
    CredentialsError,
    FoundCredential,
    SignInNeededError,
    find_credential,
    profile_name,
    resolve_market,
)
from epicstaff_store.cli.market_service.render import Listing, print_human, shown
from epicstaff_store.cli.output import (
    EXIT_INVALID,
    EXIT_NOT_PERMITTED,
    EXIT_OK,
    EXIT_OUTCOME_UNKNOWN,
    EXIT_SIGN_IN,
    CommandError,
    Output,
    UsageError,
    add_output_options,
    json_output_requested,
)

Handler = Callable[["Call"], Any]
DEFAULT_WAIT_MINUTES = 30
MAX_WAIT_MINUTES = 24 * 60
FIRST_POLL_SECONDS = 5.0
MAX_POLL_SECONDS = 30.0
MAX_UNREACHABLE_READS = 10
PENDING = "pending"
PENDING_REFUSED = frozenset({"rejected", "failed", "cancelled", "expired"})
HANDLER_DEFAULT = "market_service_handler"
RETURN_VIEW = "return_view"
READS = "reads"
KEPT = "kept"
FRESH = "fresh"


class Done(Exception):  # noqa: N818 - a result that ends the command early, not an error
    """A command's result with an exit code other than 0, or one printed already.

    With `--json`, a non-zero `exit_code` is the failure envelope: `code`, and the data as its
    `details`.
    """

    def __init__(
        self,
        data: Any,
        exit_code: int = EXIT_OK,
        *,
        printed: bool = False,
        code: str = "not_done",
        message: str = "the action did not succeed",
    ):
        self.data = data
        self.exit_code = exit_code
        self.printed = printed
        self.code = code
        self.message = message
        super().__init__(message)

    def failure(self) -> CommandError:
        """The failure envelope's error, for a non-zero exit code: the data as its details."""
        return CommandError(
            self.message, code=self.code, exit_code=self.exit_code, details=self.data
        )


def wait_minutes(text: str) -> int:
    """argparse type of `--wait-timeout`: whole minutes, 1 to `MAX_WAIT_MINUTES`."""
    try:
        minutes = int(text)
    except ValueError:
        minutes = 0
    if not 1 <= minutes <= MAX_WAIT_MINUTES:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_WAIT_MINUTES}")
    return minutes


def positive_number(text: str) -> int:
    """argparse type of a page or a revision number: a whole number, 1 or more."""
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError("must be a whole number, 1 or more")
    return number


def profile_argument(text: str) -> str:
    try:
        return profile_name(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def group(
    parent: argparse._SubParsersAction, name: str, help_text: str, *, dest: str
) -> argparse._SubParsersAction:
    """A command group: `parent name <command>`."""
    parser = parent.add_parser(name, help=help_text, description=help_text)
    return parser.add_subparsers(dest=dest, required=True, metavar="command")


def leaf(
    parent: argparse._SubParsersAction,
    name: str,
    help_text: str,
    handler: Handler,
    *,
    human_only: bool = False,
    paged: bool = False,
    market: bool = True,
    person: str = SOMETIMES,
    data: tuple[str, ...] = MARKET_ANSWER,
    columns: tuple[Column, ...] | None = None,
) -> argparse.ArgumentParser:
    """A command that talks to a market service, with the common options.

    `human_only`: it may become a pending action (`--wait`, `--wait-timeout`).
    `paged`: it lists (`--page`, `--all`). `market`: it takes `--market` and
    `--profile` (only `market profiles` does not). `person` and `data`: what `describe` says
    (`command_info`). `columns`: what a person reads of a list (`columns`); without, every plain
    field.
    """
    parser = parent.add_parser(name, help=help_text, description=help_text)
    parser.set_defaults(**{HANDLER_DEFAULT: handler})
    describe_as(parser, data=data, network=market, person=person if market else NEVER)
    listed = getattr(parent, "_prog_prefix", "").rsplit(" ", 1)[-1] if name == "list" else name
    parser.set_defaults(
        result_noun=_NOUNS.get(listed, listed.replace("-", " ")), result_columns=columns
    )
    if market:
        parser.add_argument(
            "--market",
            metavar="URL",
            help="the market's address: https://, or http:// for localhost, 127.0.0.1 or [::1]; "
            "without a scheme, http for those and https for any other host (default: "
            "EPICSTAFF_MARKET_URL, then the default market of `market login`)",
        )
        parser.add_argument(
            tls.INSECURE_OPTION,
            action="store_true",
            help="skip TLS certificate checks, for a market you run behind a private CA; anyone "
            "between you and it can read and change the traffic (also "
            f"{tls.INSECURE_ENVIRONMENT_VARIABLE}=1); never kept",
        )
        parser.add_argument(
            "--profile",
            type=profile_argument,
            metavar="NAME",
            help="the kept credential to use (default: EPICSTAFF_MARKET_PROFILE, then the "
            "market's default profile)",
        )
    add_output_options(parser)
    if paged:
        pages = parser.add_mutually_exclusive_group()
        pages.add_argument("--page", type=positive_number, metavar="N", help="the page to show")
        pages.add_argument("--all", action="store_true", help="every page, as one list")
    if human_only:
        parser.add_argument(
            "--wait",
            action="store_true",
            help="with a token: follow the pending action until its owner decides",
        )
        parser.add_argument(
            "--wait-timeout",
            type=wait_minutes,
            metavar="MINUTES",
            default=DEFAULT_WAIT_MINUTES,
            help=f"stop waiting after this many minutes, exit 3 (default: {DEFAULT_WAIT_MINUTES})",
        )
    return parser


_NOUNS = {
    "pending": "pending actions",
    "history": "entries",
    "log": "entries",
    "queue": "pages",
    "plugin-ids": "plugin ids",
    "key-uploads": "uploads",
    "check-exceptions": "check exceptions",
    "read-tokens": "read tokens",
    "admins": "administrators",
}


def is_market_service_command(arguments: argparse.Namespace) -> bool:
    return getattr(arguments, HANDLER_DEFAULT, None) is not None


def run(arguments: argparse.Namespace) -> int:
    """Run a market service command and return its exit code."""
    output = Output(json_mode=json_output_requested(getattr(arguments, "json", False)))
    call = Call(arguments, output)
    listing = Listing(
        noun=getattr(arguments, "result_noun", None),
        page=getattr(arguments, "page", None),
        every_page=getattr(arguments, "all", False),
        columns=getattr(arguments, "result_columns", None),
    )

    def human(data: Any) -> None:
        print_human(data, listing, output.style)

    try:
        with (
            output.standard_output_reserved(),
            tls.run(asked=getattr(arguments, "insecure", False), say=output.note),
        ):
            data = execute(call)
    except Done as done:
        if done.exit_code == EXIT_OK or not output.json_mode:
            if not done.printed:
                output.success(done.data, human=human)
            elif done.exit_code == EXIT_OK:
                output.print_hint()
            if done.exit_code != EXIT_OK:
                output.note(f"epicstaff-store: {done.code}: {done.message}")
            return done.exit_code
        return output.failure(done.failure())
    except CommandError as error:
        return output.failure(error)
    except UsageError as error:
        return output.failure(error.command_error())
    except KeyboardInterrupt:
        return output.failure(
            CommandError("stopped", code="interrupted", exit_code=EXIT_OUTCOME_UNKNOWN)
        )
    output.success(data, human=human)
    return EXIT_OK


def execute(call: "Call") -> Any:
    """Run the command `call` holds and close its client: its result.

    Raises:
        Done, CommandError, UsageError, KeyboardInterrupt: As the command ends.
    """
    try:
        return getattr(call.arguments, HANDLER_DEFAULT)(call)
    finally:
        call.close()


class Call:
    """One run of a market service command: its arguments, market, credential and client.

    `arguments.person`, set only by the terminal UI, answers the questions a person is asked
    (`confirm.Person`)."""

    def __init__(self, arguments: argparse.Namespace, output: Output):
        self.arguments = arguments
        self.output = output
        self.terminal = Terminal(
            allowed=prompts.prompting_allowed(
                no_input=getattr(arguments, "no_input", False), json_mode=output.json_mode
            ),
            argv=getattr(arguments, "command_line", None),
            person=getattr(arguments, "person", None),
        )
        self._origin: str | None = None
        self._credential: FoundCredential | None = None
        self._client: MarketClient | None = None
        self.return_view: str | None = getattr(arguments, RETURN_VIEW, None)
        self.reads: str | None = getattr(arguments, READS, None)

    def close(self) -> None:
        if self._client is not None:
            self._client.__exit__(None, None, None)

    @property
    def origin(self) -> str:
        if self._origin is None:
            try:
                origin = resolve_market(getattr(self.arguments, "market", None))
            except ValueError as error:
                raise UsageError(f"--market: {error}") from None
            except CredentialsError as error:
                raise UsageError(str(error)) from None
            if origin is None:
                origin = self._asked_market()
            if origin is None:
                raise UsageError(
                    "which market? Give --market <url>, set EPICSTAFF_MARKET_URL, or log in "
                    "with `epicstaff-store market login --market <url>`"
                )
            self._origin = origin
        return self._origin

    def _asked_market(self) -> str | None:
        """The market a person types when none is named or kept; None when nobody can be asked."""
        while True:
            answer = self.terminal.line("Market address (https://...): ")
            if answer is None:
                return None
            try:
                return resolve_market(answer.strip())
            except ValueError as error:
                self.output.note(f"  {error}")

    @property
    def credential(self) -> FoundCredential:
        if self._credential is None:
            try:
                found = find_credential(self.origin, getattr(self.arguments, "profile", None))
            except SignInNeededError as error:
                raise CommandError(
                    str(error), code="not_signed_in", exit_code=EXIT_SIGN_IN
                ) from None
            except CredentialsError as error:
                raise UsageError(str(error)) from None
            if found is None:
                raise CommandError(
                    f"nothing is kept for {self.origin}: run `epicstaff-store market login "
                    f"--market {self.origin}`, or set {TOKEN_ENVIRONMENT_VARIABLE}",
                    code="not_signed_in",
                    exit_code=EXIT_SIGN_IN,
                )
            self._credential = found
        return self._credential

    @property
    def client(self) -> MarketClient:
        if self._client is None:
            self._client = MarketClient(self.origin, self.credential.secret)
        return self._client

    @property
    def profile(self) -> str | None:
        """The kept profile the credential is, None for `EPICSTAFF_MARKET_TOKEN`'s: with the
        origin, whose reads a kept one is."""
        profile = self.credential.profile
        return profile.name if profile is not None else None

    def get(self, path: str, params: dict[str, str | None] | None = None) -> Any:
        query = _clean(params)
        return self._kept_read(
            path, query, lambda: self.client.request_json("GET", path, params=query).data
        )

    def list(self, path: str, params: dict[str, str | None] | None = None) -> Any:
        """GET a list, as `--page` and `--all` ask."""
        query = _clean(params) or {}
        page = getattr(self.arguments, "page", None)
        if page is not None:
            query["page"] = str(page)
        every_page = getattr(self.arguments, "all", False)
        return self._kept_read(
            path,
            {**query, "all": "1"} if every_page else query,
            lambda: self.client.paged(path, query, every_page=every_page),
        )

    def view(self, path: str) -> Any:
        """The view at `path` (`views`), kept for this process; read again for `FRESH`."""
        return views.read(self.client, self.profile, path, fresh=self.reads == FRESH)

    def _kept_read(self, path: str, query: dict[str, str] | None, read: Callable[[], Any]) -> Any:
        if self.reads is None:
            return read()
        kept = f"{path}?{urlencode(sorted(query.items()))}" if query else path
        key = (self.origin, self.profile, kept)
        return views.CACHE.read(key, read, fresh=self.reads == FRESH)

    def send(
        self, method: str, path: str, body: Any = None, *, params: dict[str, str] | None = None
    ) -> Any:
        """A state-changing request that is not human-only; a pending action is still followed,
        in case the market treats it as one. `params`: its query (a `DELETE` has no body)."""
        return self._finish(self._send(method, path, body, params=params))

    def confirmed(self, method: str, path: str, body: dict[str, Any], *, why: str) -> Any:
        """A request the market confirms on both channels (a key, a token): password and code."""
        self.require_session(why)
        confirm = self.terminal.confirmation(code_required=False, why=why)
        return self._finish(self._send(method, path, {**body, "confirm": confirm}))

    def decide(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        confirm: bool,
        why: str,
    ) -> Any:
        """A human-only action. `confirm`: from a CLI session it needs the password and a code
        (an admin decision); a developer's human-only action needs none."""
        payload = dict(body or {})
        if self.credential.is_session and confirm:
            payload["confirm"] = self.terminal.confirmation(code_required=True, why=why)
        try:
            answer = self._send(method, path, payload or None)
        except MarketError as error:
            if error.code == "human_decision_required":
                error.details = {
                    **(error.details if isinstance(error.details, dict) else {}),
                    "command": self.terminal.command_line(for_another_credential=True),
                }
                message = (
                    f"{error}: a person signed in with `epicstaff-store market login` runs it, "
                    "or a token with the area's request scope asks them to approve it"
                )
                error.args = (message,)
            raise
        return self._finish(answer)

    def _send(
        self, method: str, path: str, body: Any, *, params: dict[str, str] | None = None
    ) -> Answer:
        query = self._with_return_view(params)
        try:
            return self._written(
                path, lambda: self.client.request_json(method, path, params=query, json_body=body)
            )
        except MarketError as error:
            # A route the market confirms that this tool did not know to: ask once and retry.
            if (
                error.code != "confirmation_required"
                or not self.credential.is_session
                or not isinstance(body, dict | type(None))
            ):
                raise
            why = "the market asks for your password and code"
            confirm = self.terminal.confirmation(code_required=False, why=why)
            return self._written(
                path,
                lambda: self.client.request_json(
                    method, path, params=query, json_body={**(body or {}), "confirm": confirm}
                ),
            )

    def upload_raw(
        self, path: str, file: BinaryIO, content_type: str, params: dict[str, str]
    ) -> Answer:
        """A write whose body is a file (an image): with `return_view`, as every write."""
        query = self._with_return_view(params) or {}
        return self._written(path, lambda: self.client.upload_raw(path, file, content_type, query))

    def upload_multipart(self, path: str, parts: builtins.list[tuple[str, Any]]) -> Answer:
        """A multipart write (a package upload). Never with `return_view`: the market refuses it
        on the upload."""
        return self._written(
            path, lambda: self.client.upload_multipart(path, parts), asks_view=False
        )

    def _with_return_view(self, params: dict[str, str] | None) -> dict[str, str] | None:
        """`params` with the `return_view` asked, for a market known to serve views only."""
        if self.return_view is None or views.supports(self.origin) is not True:
            return params
        return {**(params or {}), views.RETURN_VIEW: self.return_view}

    def _written(self, path: str, write: Callable[[], Answer], *, asks_view: bool = True) -> Answer:
        """Run a write and keep the view cache true after it (`views.written`): the view it
        answered with, a 409's included, is kept."""
        asked = self.return_view if asks_view else None
        try:
            answer = write()
        except MarketError as error:
            # A refusal changed nothing, but a 409 says what was shown is stale, and no answer
            # or a server error leaves the outcome unknown.
            if error.status == 409 or error.transient:
                views.written(self.origin, self.profile, path, asked, error.document)
            raise
        views.written(self.origin, self.profile, path, asked, answer.data)
        return answer

    def require_session(self, why: str) -> None:
        """Exit 5 for a token. `why` is what the command does ("changing your password") or why
        it needs a person ("creating a token needs your password and a code"): the message reads
        right with either, as its own clause."""
        if not self.credential.is_session:
            raise CommandError(
                f"{why}: only your personal sign-in may do this, never a token "
                "(`epicstaff-store market login`)",
                code="personal_sign_in_required",
                exit_code=EXIT_NOT_PERMITTED,
            )

    def _finish(self, answer: Answer) -> Any:
        pending = answer.data.get("pending_action") if isinstance(answer.data, dict) else None
        if answer.status != 202 or not isinstance(pending, dict):
            return answer.data
        identifier = pending.get("id")
        if self.output.json_mode:
            self.output.emit(
                "pending_action_created",
                id=identifier,
                summary=pending.get("summary"),
                expires_at=pending.get("expires_at"),
            )
        else:
            self.output.note(
                f"pending action {shown(identifier)}: {shown(pending.get('summary'))}; its owner "
                "approves it in the console or with `epicstaff-store market account pending "
                f"approve {shown(identifier)}`; expires {shown(pending.get('expires_at'))}"
            )
        if not getattr(self.arguments, "wait", False) or not isinstance(identifier, str):
            return answer.data
        return self.follow_pending(identifier, self.arguments.wait_timeout)

    def follow_pending(self, identifier: str, minutes: int) -> Any:
        """Poll a pending action until it is decided; raise `Done` unless it succeeded."""
        path = f"/pending-actions/{segment(identifier)}"
        deadline = time.monotonic() + minutes * 60
        delay = FIRST_POLL_SECONDS
        unreachable_reads = 0
        action: Any = None
        last_status: Any = PENDING
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.output.note(
                        f"stopped waiting after {minutes} minutes; it is still pending"
                    )
                    raise Done(
                        action,
                        EXIT_OUTCOME_UNKNOWN,
                        code="outcome_unknown",
                        message="still pending when the wait ended",
                    )
                time.sleep(min(delay, remaining))
                delay = min(delay * 2, MAX_POLL_SECONDS)
                try:
                    action = self.get(path)
                except MarketError as error:
                    if error.status == 429:
                        if error.retry_after_seconds is not None:
                            delay = max(delay, float(error.retry_after_seconds))
                        continue
                    if not error.transient:
                        raise Done(
                            action,
                            EXIT_OUTCOME_UNKNOWN,
                            code="outcome_unknown",
                            message=f"the market refused the status read: {error.code}: {error}",
                        ) from None
                    unreachable_reads += 1
                    if unreachable_reads >= MAX_UNREACHABLE_READS:
                        raise Done(action, EXIT_OUTCOME_UNKNOWN, code="outcome_unknown") from None
                    continue
                unreachable_reads = 0
                status = action.get("status") if isinstance(action, dict) else None
                result = action.get("result") if isinstance(action, dict) else None
                if status != last_status:
                    last_status = status
                    self.output.emit("pending_action_status", id=identifier, status=status)
                # Approved, but the action it holds has not run yet: its result comes next.
                if status == PENDING or (status == "approved" and result is None):
                    continue
                if status == "approved" and _result_succeeded(action):
                    return action
                self.output.note(f"the pending action is {shown(status)}")
                if status in PENDING_REFUSED or status == "approved":
                    raise Done(
                        action,
                        EXIT_INVALID,
                        code=f"pending_action_{shown(status)}",
                        message=f"the pending action is {shown(status)}",
                    )
                raise Done(action, EXIT_OUTCOME_UNKNOWN, code="outcome_unknown")
        except KeyboardInterrupt:
            raise Done(action, EXIT_OUTCOME_UNKNOWN, code="outcome_unknown") from None


def _result_succeeded(action: dict[str, Any]) -> bool:
    result = action.get("result")
    status = result.get("status") if isinstance(result, dict) else None
    return isinstance(status, int) and 200 <= status < 300


def _clean(params: dict[str, str | None] | None) -> dict[str, str] | None:
    if not params:
        return None
    return {key: value for key, value in params.items() if value is not None}


def read_text_file(path: Any, what: str, *, limit: int = 1024 * 1024) -> str:
    """A text file a person names (`--file`, `--reason-file`), as a usage error when unreadable."""
    try:
        with open(path, "rb") as file:
            data = file.read(limit + 1)
    except OSError as error:
        raise UsageError(f"cannot read {what} {path}: {error.strerror}") from None
    if len(data) > limit:
        raise UsageError(f"{what} {path} is larger than {limit} bytes")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise UsageError(f"{what} {path} is not UTF-8 text") from None
