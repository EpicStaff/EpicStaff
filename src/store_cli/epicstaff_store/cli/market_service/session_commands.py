"""`market login | logout | whoami | profiles`: the credentials this machine keeps.

POST   /api/cli/session             {email, password, label}: 201 the CLI session, or 200
                                    {two_factor_required, challenge, expires_at}
POST   /api/cli/session/two-factor  {challenge, code}: 201 the CLI session
DELETE /api/cli/session             ends the CLI session that calls it
GET    /api/cli/whoami              the account, the credential and what it may do
"""

import argparse
import socket
import sys
from typing import Any

from epicstaff_store.cli.market_service import views
from epicstaff_store.cli.market_service.call import Call, Done, leaf
from epicstaff_store.cli.market_service.client import MarketClient, MarketError
from epicstaff_store.cli.market_service.confirm import CODE_PROMPT, PASSWORD_PROMPT
from epicstaff_store.cli.market_service.profiles import (
    CLI_SESSION,
    DEFAULT_PROFILE_NAME,
    TOKEN_ENVIRONMENT_VARIABLE,
    CredentialsError,
    Profile,
    Secret,
    SignInNeededError,
    chosen_profile_name,
    forget_profile,
    kept_profile,
    list_profiles,
    market_profiles,
    now_text,
    parse_secret,
    store_profile,
    token_in_environment,
)
from epicstaff_store.cli.market_service.render import shown
from epicstaff_store.cli.output import EXIT_TRY_LATER, UsageError

MAX_LABEL_LENGTH = 64
WHY_LOGIN = "signing in takes your password"


def register(market_commands: argparse._SubParsersAction) -> None:
    login_command = leaf(
        market_commands,
        "login",
        "sign in to a market service with your e-mail, password and code (a CLI session for "
        "hours), or keep an API token for it",
        login,
        data=("market", "profile", "kind", "file", "account", "session or whoami"),
    )
    login_command.add_argument(
        "--email", help="your account's e-mail address (default: asked at the terminal)"
    )
    login_command.add_argument(
        "--label",
        help="the CLI session's name in your account's session list "
        "(default: epicstaff-store on <this computer's name>)",
    )
    login_command.add_argument(
        "--default",
        action="store_true",
        help="make this market and profile the ones commands use when none is named",
    )
    token = login_command.add_mutually_exclusive_group()
    token.add_argument(
        "--token-stdin",
        action="store_true",
        help="keep an API token (esm_dt_ or esm_at_) read from standard input, instead of "
        "signing in",
    )
    token.add_argument(
        "--token",
        action="store_true",
        help="keep an API token, asked at the terminal without echoing it",
    )

    logout_command = leaf(
        market_commands,
        "logout",
        "end the CLI session on the market and forget it here; a token is only forgotten",
        logout,
        data=("market", "forgotten: [{profile, kind, ended_on_market}]"),
    )
    logout_command.add_argument(
        "--all", action="store_true", help="every profile kept for the market"
    )

    leaf(
        market_commands,
        "whoami",
        "ask the market who the credential belongs to and what it may do",
        whoami,
    )
    leaf(
        market_commands,
        "profiles",
        "list the markets and profiles kept on this machine, without their secrets (no network)",
        profiles,
        market=False,
        data=("the markets and profiles kept, never a secret",),
    )


def login(call: Call) -> Any:
    arguments = call.arguments
    origin = call.origin
    try:
        name = chosen_profile_name(arguments.profile) or DEFAULT_PROFILE_NAME
    except CredentialsError as error:
        raise UsageError(str(error)) from None
    if arguments.token_stdin or arguments.token:
        profile, identity = _token_profile(call, name)
    else:
        profile, identity = _session_profile(call, name)
    try:
        path = store_profile(origin, profile, make_default=arguments.default)
    except CredentialsError as error:
        raise UsageError(str(error)) from None
    # The profile may have held another account: none of its reads may show for this one.
    views.forget(origin, name)
    call.output.note(
        f"signed in to {origin} as {shown(profile.email)} ({shown(profile.role)}), "
        f"profile {name}, {profile.kind.replace('_', ' ')}"
        + (f", expires {shown(profile.expires_at)}" if profile.expires_at else "")
    )
    call.output.note(f"kept in {path}")
    if token_in_environment():
        call.output.note(f"note: {TOKEN_ENVIRONMENT_VARIABLE} is set, and is used instead")
    profile_option = f" --profile {name}" if arguments.profile else ""
    call.output.hint(f"epicstaff-store market whoami --market {origin}{profile_option}")
    return {"market": origin, "profile": name, "kind": profile.kind, "file": str(path), **identity}


def _token_profile(call: Call, name: str) -> tuple[Profile, dict[str, Any]]:
    if call.arguments.token_stdin:
        text = sys.stdin.readline()
    else:
        text = call.terminal.secret(f"API token for {call.origin}: ", why="the token is asked for")
    try:
        secret = parse_secret(text)
    except ValueError as error:
        raise UsageError(str(error)) from None
    with MarketClient(call.origin, secret) as client:
        identity = client.request_json("GET", "/whoami").data
    account = _object(identity, "account")
    credential = _object(identity, "credential")
    if credential.get("kind") != secret.kind:
        raise MarketError(
            "the market describes another kind of credential than the one given",
            code="answer_invalid",
        )
    profile = Profile(
        name=name,
        kind=secret.kind,
        secret=secret,
        account_id=_text(account.get("id")),
        email=_text(account.get("email")),
        role=_text(account.get("kind")),
        label=_text(credential.get("label")),
        expires_at=_text(credential.get("expires_at")),
        saved_at=now_text(),
    )
    return profile, {"whoami": identity}


def _session_profile(call: Call, name: str) -> tuple[Profile, dict[str, Any]]:
    terminal = call.terminal
    email = call.arguments.email or terminal.text("E-mail: ", why=WHY_LOGIN)
    password = terminal.secret(PASSWORD_PROMPT, why=WHY_LOGIN)
    label = call.arguments.label or _default_label()
    if len(label) > MAX_LABEL_LENGTH:
        raise UsageError(f"--label is at most {MAX_LABEL_LENGTH} characters")
    with MarketClient(call.origin, None) as client:
        answer = client.request_json(
            "POST", "/session", json_body={"email": email, "password": password, "label": label}
        ).data
        if isinstance(answer, dict) and answer.get("two_factor_required") is True:
            code = terminal.secret(CODE_PROMPT, why=WHY_LOGIN)
            answer = client.request_json(
                "POST",
                "/session/two-factor",
                json_body={"challenge": answer.get("challenge"), "code": code.strip()},
            ).data
    if not isinstance(answer, dict):
        raise MarketError("the market's answer is not a sign-in", code="answer_invalid")
    try:
        secret = parse_secret(answer.get("token") if isinstance(answer.get("token"), str) else "")
    except ValueError:
        raise MarketError(
            "the market answered without a CLI session", code="answer_invalid"
        ) from None
    if secret.kind != CLI_SESSION:
        raise MarketError("the market answered without a CLI session", code="answer_invalid")
    session = _object(answer, "session")
    account = _object(answer, "account")
    two_factor = answer.get("two_factor") if isinstance(answer.get("two_factor"), dict) else {}
    if two_factor.get("enrollment_required") is True:
        call.output.note(
            "note: this market requires two-factor sign-in: set it up with "
            "`epicstaff-store market account two-factor enable`; until then only your account's "
            "own commands work"
        )
    profile = Profile(
        name=name,
        kind=CLI_SESSION,
        secret=secret,
        account_id=_text(account.get("id")),
        email=_text(account.get("email")),
        role=_text(answer.get("role")),
        label=_text(session.get("label")),
        expires_at=_text(session.get("expires_at")),
        saved_at=now_text(),
    )
    shown_answer = {key: value for key, value in answer.items() if key != "token"}
    return profile, shown_answer


def logout(call: Call) -> Any:
    origin = call.origin
    try:
        if call.arguments.all:
            chosen = market_profiles(origin)
        else:
            # The file's profile, even when EPICSTAFF_MARKET_TOKEN is set: logout ends what is kept.
            found = kept_profile(origin, call.arguments.profile)
            chosen = [found] if found is not None else []
    except SignInNeededError:
        chosen = []
    except CredentialsError as error:
        raise UsageError(str(error)) from None
    results = []
    for profile in chosen:
        ended = None
        if profile.is_session:
            ended = _end_session(call, profile.secret)
        try:
            forget_profile(origin, profile.name)
        except CredentialsError as error:
            raise UsageError(str(error)) from None
        views.forget(origin, profile.name)
        results.append({"profile": profile.name, "kind": profile.kind, "ended_on_market": ended})
        if profile.is_session:
            call.output.note(f"signed out: the CLI session of profile {profile.name} ended")
        else:
            call.output.note(
                f"forgot the {profile.kind.replace('_', ' ')} of profile {profile.name}; it still "
                "works until it expires: revoke it in the console or with `market dev tokens "
                "revoke` / `market admin tokens revoke` if it should stop now"
            )
    if not chosen:
        call.output.note(f"nothing is kept for {origin}")
    if token_in_environment():
        call.output.note(f"note: {TOKEN_ENVIRONMENT_VARIABLE} is set, and is still used")
    return {"market": origin, "forgotten": results}


def _end_session(call: Call, secret: Secret) -> bool:
    """End a CLI session on the market. False when it had ended already."""
    with MarketClient(call.origin, secret) as client:
        try:
            client.request_json("DELETE", "/session")
        except MarketError as error:
            if error.status == 401:
                return False
            if error.exit_code == EXIT_TRY_LATER:
                raise Done(
                    {"market": call.origin},
                    EXIT_TRY_LATER,
                    code=error.code,
                    message=f"{error}; the session is still kept here: run `market logout` again",
                ) from None
            raise
    return True


def whoami(call: Call) -> Any:
    return call.get("/whoami")


def profiles(call: Call) -> Any:
    try:
        return list_profiles()
    except CredentialsError as error:
        raise UsageError(str(error)) from None


def _default_label() -> str:
    host = shown(socket.gethostname()) or "this computer"
    return f"epicstaff-store on {host}"[:MAX_LABEL_LENGTH]


def _object(document: Any, key: str) -> dict[str, Any]:
    value = document.get(key) if isinstance(document, dict) else None
    if not isinstance(value, dict):
        raise MarketError(f"the market's answer has no {key}", code="answer_invalid")
    return value


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
