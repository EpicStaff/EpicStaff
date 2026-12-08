"""`market account ...`: your own account, as an administrator or a developer.

Every command here but `setup` and `pending show|cancel` needs your personal sign-in (a CLI
session): no token reaches an account. Passwords, codes, a new two-factor secret and recovery
codes are read from and shown on the terminal only.
"""

import argparse
from typing import Any
from urllib.parse import parse_qs, urlsplit

from epicstaff_plugin.cli.command_info import ALWAYS, SOMETIMES
from epicstaff_plugin.cli.market_service import columns
from epicstaff_plugin.cli.market_service.call import Call, Done, group, leaf
from epicstaff_plugin.cli.market_service.client import MarketClient, MarketError, segment
from epicstaff_plugin.cli.market_service.profiles import market_option, market_origin
from epicstaff_plugin.cli.market_service.render import shown
from epicstaff_plugin.cli.output import EXIT_INVALID, UsageError
from epicstaff_plugin.cli.prompts import SECRET, prompted

WHY_PASSWORD = "a password is typed by a person"
WHY_TWO_FACTOR = "two-factor sign-in is set up by a person, and its secret is shown only to them"
WHY_APPROVE = "approving a pending action needs your password and a code"


def register(market_commands: argparse._SubParsersAction) -> None:
    account = group(
        market_commands,
        "account",
        "your own account: set it up, password, display name, two-factor sign-in, CLI sessions, "
        "pending actions",
        dest="account_command",
    )

    setup = leaf(
        account,
        "setup",
        "set up a new account from its one-time setup link, choosing its password",
        setup_account,
        person=ALWAYS,
    )
    prompted(
        setup.add_argument(
            "link",
            nargs="?",
            metavar="LINK",
            help="the setup link (https://<market>/setup#<token>) or its token; asked at the "
            "terminal when left out, which keeps it out of your shell history",
        ),
        "Setup link",
        SECRET,
    )

    leaf(
        account,
        "password",
        "change your password (asked at the terminal)",
        change_password,
        person=ALWAYS,
    )

    name = group(account, "name", "your display name", dest="name_command")
    name_set = leaf(name, "set", "change your display name (developers)", set_display_name)
    name_set.add_argument("display_name", metavar="NAME", help="the new display name")

    two_factor = group(account, "two-factor", "two-factor sign-in", dest="two_factor_command")
    leaf(two_factor, "status", "whether two-factor sign-in is on", two_factor_status)
    leaf(
        two_factor,
        "enable",
        "turn two-factor sign-in on: shows the secret and recovery codes on the terminal only",
        two_factor_enable,
        person=ALWAYS,
    )
    leaf(two_factor, "disable", "turn two-factor sign-in off", two_factor_disable, person=ALWAYS)

    sessions = group(account, "sessions", "your CLI sessions", dest="sessions_command")
    leaf(
        sessions,
        "list",
        "list your active CLI sessions",
        sessions_list,
        columns=columns.SESSIONS,
    )
    end = leaf(sessions, "end", "end one CLI session, or all of them", sessions_end)
    which = end.add_mutually_exclusive_group(required=True)
    which.add_argument("session_id", nargs="?", metavar="ID", help="the session to end")
    which.add_argument("--all", action="store_true", help="every CLI session, this one too")

    pending = group(
        account,
        "pending",
        "pending actions: what your tokens asked you to decide",
        dest="pending_command",
    )
    pending_list = leaf(
        pending,
        "list",
        "list your pending actions",
        pending_list_command,
        paged=True,
        columns=columns.PENDING_ACTIONS,
    )
    pending_list.add_argument(
        "--status",
        choices=("pending", "all"),
        default="pending",
        help="pending only (default), or every action of the last days",
    )
    for name, help_text, handler in (
        ("show", "show a pending action; its request body to its owner only", pending_show),
        (
            "approve",
            "approve a pending action: it runs as you (needs your password and a code)",
            pending_approve,
        ),
        ("reject", "reject a pending action: nothing runs", pending_reject),
        ("cancel", "cancel a pending action (its owner, or the token that asked)", pending_cancel),
    ):
        command = leaf(
            pending, name, help_text, handler, person=ALWAYS if name == "approve" else SOMETIMES
        )
        command.add_argument("action_id", metavar="ID", help="the pending action's id")


def setup_account(call: Call) -> Any:
    text = call.arguments.link or call.terminal.secret(
        "Setup link: ", why="the setup link is asked for"
    )
    origin, token = _setup_link(call, text.strip())
    with MarketClient(origin, None) as client:
        account = client.request_json(
            "POST", "/account-setup/inspect", json_body={"token": token}
        ).data
        email = shown(account.get("email")) if isinstance(account, dict) else ""
        kind = shown(account.get("kind")) if isinstance(account, dict) else ""
        call.output.note(f"setting up the {kind} account {email} at {origin}")
        password = call.terminal.new_password(why=WHY_PASSWORD)
        answer = client.request_json(
            "POST", "/account-setup", json_body={"token": token, "password": password}
        ).data
    call.output.note(
        f"done: sign in with `epicstaff-plugin market login {market_option(origin)} --email {email}`"
    )
    return answer if answer is not None else {"account": account}


def _setup_link(call: Call, text: str) -> tuple[str, str]:
    if not text.lower().startswith(("https://", "http://")):
        return call.origin, text
    parts = urlsplit(text)
    allow_http = getattr(call.arguments, "allow_http", False)
    try:
        origin = market_origin(f"{parts.scheme}://{parts.netloc}", allow_http=allow_http)
    except ValueError as error:
        raise UsageError(f"the setup link: {error}") from None
    if call.arguments.market:
        try:
            named = market_origin(call.arguments.market, allow_http=allow_http)
        except ValueError as error:
            raise UsageError(f"--market: {error}") from None
        if named != origin:
            raise UsageError(f"the setup link is for {origin}, not {named}")
    token = parts.fragment or (parse_qs(parts.query).get("token") or [""])[0]
    if not token:
        raise UsageError("the setup link holds no token: copy the whole link")
    return origin, token


def change_password(call: Call) -> Any:
    call.require_session("changing your password")
    current = call.terminal.secret("Current password: ", why=WHY_PASSWORD)
    new = call.terminal.new_password(why=WHY_PASSWORD)
    answer = call.send(
        "PUT", "/account/password", {"current_password": current, "new_password": new}
    )
    call.output.note("password changed; your other sessions ended")
    return answer


def set_display_name(call: Call) -> Any:
    call.require_session("changing your display name")
    return call.send("PUT", "/account/display-name", {"display_name": call.arguments.display_name})


def two_factor_status(call: Call) -> Any:
    return call.get("/account/two-factor")


def two_factor_enable(call: Call) -> Any:
    terminal = call.terminal
    call.require_session("setting up two-factor sign-in")
    terminal.require(WHY_TWO_FACTOR)
    started = call.send("POST", "/account/two-factor")
    if not isinstance(started, dict):
        raise MarketError("the market's answer has no secret", code="answer_invalid")
    terminal.show(
        "Add this account to your authenticator app, with the address or the secret:\n"
        f"  {shown(started.get('otpauth_uri'))}\n"
        f"  secret: {shown(started.get('secret'))}\n"
        f"It is valid until {shown(started.get('expires_at'))}.",
        why=WHY_TWO_FACTOR,
    )
    code = terminal.secret("Code from your authenticator app: ", why=WHY_TWO_FACTOR)
    password = terminal.secret("Password: ", why=WHY_TWO_FACTOR)
    confirmed = call.send(
        "POST", "/account/two-factor/confirm", {"code": code.strip(), "current_password": password}
    )
    codes = confirmed.get("recovery_codes") if isinstance(confirmed, dict) else None
    if isinstance(codes, list):
        terminal.show(
            "Recovery codes, each good once, shown only now. Keep them somewhere safe:\n"
            + "\n".join(f"  {shown(code)}" for code in codes),
            why=WHY_TWO_FACTOR,
        )
    call.output.note("two-factor sign-in is on; your other sessions ended")
    return {"enabled": True, "recovery_codes_shown": isinstance(codes, list)}


def two_factor_disable(call: Call) -> Any:
    call.require_session("turning two-factor sign-in off")
    password = call.terminal.secret("Password: ", why=WHY_TWO_FACTOR)
    code = call.terminal.secret("Code from your authenticator app: ", why=WHY_TWO_FACTOR)
    return call.send("DELETE", "/account/two-factor", {"password": password, "code": code.strip()})


def sessions_list(call: Call) -> Any:
    return call.get("/account/cli-sessions")


def sessions_end(call: Call) -> Any:
    if call.arguments.all:
        return call.send("DELETE", "/account/cli-sessions")
    call.send("DELETE", f"/account/cli-sessions/{segment(call.arguments.session_id)}")
    return {"ended": call.arguments.session_id}


def pending_list_command(call: Call) -> Any:
    return call.list("/account/pending-actions", {"status": call.arguments.status})


def pending_show(call: Call) -> Any:
    return call.get(_pending_path(call))


def pending_approve(call: Call) -> Any:
    call.require_session("approving a pending action")
    confirm = call.terminal.confirmation(code_required=True, why=WHY_APPROVE)
    action = call.send("POST", f"{_pending_path(call)}/approve", {"confirm": confirm})
    status = action.get("status") if isinstance(action, dict) else None
    if status == "failed":
        raise Done(
            action,
            EXIT_INVALID,
            code="pending_action_failed",
            message="approved, but the action failed when it ran",
        )
    return action


def pending_reject(call: Call) -> Any:
    return call.send("POST", f"{_pending_path(call)}/reject", {})


def pending_cancel(call: Call) -> Any:
    return call.send("POST", f"{_pending_path(call)}/cancel", {})


def _pending_path(call: Call) -> str:
    return f"/pending-actions/{segment(call.arguments.action_id)}"
