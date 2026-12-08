"""The terminal UI's task flows, as data: each step names an existing command and where its
arguments come from (`engine`). The commands do the work; a flow only orders them, carries one
step's result into the next, and remembers what the next visit needs (`state`).

The local step that builds the package is "Pack"; the market's own build and checks are
"Market check". Neither is ever called "build".

What a person types that only they may (a password, a code) is never a field here: the command
asks for it, and the UI opens a masked dialog for that question.
"""

from epicstaff_plugin.tui.engine import Asked, Choose, Fixed, Flow, Known, Step, Watch
from epicstaff_plugin.tui.session import kept_profiles

DEVELOPER = frozenset({"developer"})
ADMIN = frozenset({"admin"})


# --- sign in -------------------------------------------------------------------------------------

SIGN_IN = Flow(
    key="sign-in",
    title="Sign in",
    summary="choose a kept sign-in or sign in to a market, check who you are, sign out",
    steps=(
        Step(
            "profiles",
            "Choose a kept sign-in",
            "market profiles",
            explain="The markets and profiles kept on this computer. Choose one to work with; "
            "the next visit starts with it.",
            choose=Choose(
                remember={"market": "market", "profile": "profile", "role": "role"},
                columns=("market", "profile", "email", "role", "kind", "expires_at"),
                flatten=kept_profiles,
            ),
        ),
        Step(
            "login",
            "Sign in to a market",
            "market login",
            {
                "market": Asked(Known("market"), label="Market address (https://...)"),
                "email": Asked(Known("email")),
                "profile": Asked(Known("profile"), label="Profile name (default: default)"),
                "allow_http": Asked(
                    Fixed(False), label="Allow http:// (a market on this computer)"
                ),
                "default": Asked(Fixed(False), label="Use this market and profile by default"),
            },
            explain="Signs in with your e-mail and password, and a code from your "
            "authenticator app when two-factor sign-in is on. The CLI session lasts hours; "
            "sign in again when it ends.",
            remember={
                "market": "market",
                "profile": "profile",
                "role": "role",
                "email": "account.email",
            },
        ),
        Step(
            "whoami",
            "Check who you are signed in as",
            "market whoami",
            explain="Asks the market who this sign-in belongs to and what it may do.",
            remember={"role": "account.kind", "email": "account.email"},
        ),
        Step(
            "logout",
            "Sign out",
            "market logout",
            explain="Ends the CLI session on the market and forgets it on this computer.",
            confirm="Sign out of this market and forget the sign-in here?",
            optional=True,
        ),
        Step(
            "setup",
            "Set up a new account from its link",
            "market account setup",
            {"link": Asked(label="Setup link (https://<market>/setup#...)"), "market": Fixed(None)},
            explain="For an invitation: sets the new account's password from its one-time "
            "setup link. Then sign in.",
            optional=True,
        ),
    ),
)


# --- account and access ---------------------------------------------------------------------------


def _token_steps(prefix: str, command: str, roles: frozenset[str]) -> tuple[Step, ...]:
    """List, create and revoke the API tokens of a developer (`dev`) or an administrator."""
    return (
        Step(
            f"{prefix}-tokens",
            f"Your {prefix} API tokens",
            f"market {command} tokens list",
            explain="Tokens let an agent or CI work for you with only the scopes you give them.",
            choose=Choose(
                remember={"token": "id"},
                columns=("label", "scopes", "expires_at", "last_used_at", "id"),
            ),
            roles=roles,
        ),
        Step(
            f"{prefix}-token-create",
            f"Create a {prefix} API token",
            f"market {command} tokens create",
            {
                "label": Asked(),
                "scopes": Asked(),
                "days": Asked(),
                "save_as": Asked(label="Keep it on this computer as profile (optional)"),
            },
            explain="Confirmed with your password and a code. The token is shown once, unless "
            "it is kept here as a profile.",
            roles=roles,
            optional=True,
        ),
        Step(
            f"{prefix}-token-revoke",
            f"Revoke the chosen {prefix} token",
            f"market {command} tokens revoke",
            {"token_id": Known("token"), "reason": Asked()},
            confirm="Revoke this token? Whatever uses it stops working.",
            roles=roles,
            optional=True,
        ),
    )


ACCOUNT = Flow(
    key="account",
    title="Account and access",
    summary="two-factor sign-in, sessions, pending actions, API tokens, name and password",
    steps=(
        Step("two-factor", "Two-factor sign-in", "market account two-factor status"),
        Step(
            "two-factor-enable",
            "Turn two-factor sign-in on",
            "market account two-factor enable",
            explain="Shows the secret for your authenticator app, then asks for a code and your "
            "password, and shows your recovery codes once. Your other sessions end.",
            optional=True,
        ),
        Step(
            "two-factor-disable",
            "Turn two-factor sign-in off",
            "market account two-factor disable",
            confirm="Turn two-factor sign-in off?",
            optional=True,
        ),
        Step(
            "sessions",
            "Your CLI sessions",
            "market account sessions list",
            choose=Choose(
                remember={"session": "id"},
                columns=("label", "created_at", "last_seen_at", "expires_at", "current", "id"),
            ),
        ),
        Step(
            "session-end",
            "End the chosen session",
            "market account sessions end",
            {"session_id": Known("session")},
            confirm="End this CLI session?",
            optional=True,
        ),
        Step(
            "sessions-end-all",
            "End every CLI session",
            "market account sessions end",
            {"all": Fixed(True)},
            confirm="End every CLI session, this one too? You will sign in again.",
            optional=True,
        ),
        Step(
            "pending",
            "Pending actions",
            "market account pending list",
            {"status": Asked(Fixed("pending"))},
            explain="What your tokens asked you to decide.",
            choose=Choose(
                remember={"pending_action": "id"},
                columns=("status", "summary", "token.label", "expires_at", "id"),
            ),
        ),
        Step(
            "pending-show",
            "Follow the chosen pending action",
            "market account pending show",
            {"action_id": Known("pending_action")},
            explain="Shows the action and follows it while it waits for a decision; leave and "
            "come back to it any time.",
            watch=Watch(field="status", waiting=frozenset({"pending"})),
            optional=True,
        ),
        Step(
            "pending-approve",
            "Approve the chosen pending action",
            "market account pending approve",
            {"action_id": Known("pending_action")},
            explain="It runs as you; asks for your password and a code.",
            optional=True,
        ),
        Step(
            "pending-reject",
            "Reject the chosen pending action",
            "market account pending reject",
            {"action_id": Known("pending_action")},
            confirm="Reject this pending action? Nothing runs.",
            optional=True,
        ),
        Step(
            "pending-cancel",
            "Cancel the chosen pending action",
            "market account pending cancel",
            {"action_id": Known("pending_action")},
            confirm="Cancel this pending action?",
            optional=True,
        ),
        *_token_steps("developer", "dev", DEVELOPER),
        *_token_steps("admin", "admin", ADMIN),
        Step(
            "display-name",
            "Change your display name",
            "market account name set",
            {"display_name": Asked()},
            roles=DEVELOPER,
            optional=True,
        ),
        Step(
            "password",
            "Change your password",
            "market account password",
            explain="Asks for your current password and the new one twice. Your other "
            "sessions end.",
            optional=True,
        ),
    ),
)


FLOWS: tuple[Flow, ...] = (SIGN_IN, ACCOUNT)


def flow(key: str) -> Flow:
    for candidate in FLOWS:
        if candidate.key == key:
            return candidate
    raise KeyError(f"no flow {key}")
