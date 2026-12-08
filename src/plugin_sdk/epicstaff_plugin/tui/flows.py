"""The terminal UI's task flows, as data: each step names an existing command and where its
arguments come from (`engine`). The commands do the work; a flow only orders them, carries one
step's result into the next, and remembers what the next visit needs (`state`).

The local step that builds the package is "Pack"; the market's own build and checks are
"Market check". Neither is ever called "build".

What a person types that only they may (a password, a code) is never a field here: the command
asks for it, and the UI opens a masked dialog for that question.
"""

from epicstaff_plugin.cli.market_service.uploads import PASSING_STATES, REFUSED_STATES
from epicstaff_plugin.tui.engine import Asked, Choose, Fixed, Flow, FromStep, Known, Step, Watch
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


# --- a signing key -------------------------------------------------------------------------------

SIGNING_KEY = Flow(
    key="signing-key",
    title="Set up a signing key",
    summary="pick or create a key, register it with the market, see your keys",
    steps=(
        Step(
            "choose-key",
            "Use a key you have",
            None,
            {"key": Asked(Known("key"), label="Secret key file (.key)", kind="file")},
            explain="An unencrypted minisign secret key (`epicstaff-plugin keygen` writes one). "
            "Only its path is remembered, never its content.",
            remember={"key": "key"},
        ),
        Step(
            "keygen",
            "Or create a new key",
            "keygen",
            {"out": Asked(Known("key_prefix"))},
            explain="Writes <prefix>.key and <prefix>.pub. Keep the .key to yourself, outside "
            "the plugin's folder.",
            remember={"key": "secret_key_path"},
            optional=True,
        ),
        Step(
            "register",
            "Register it with the market",
            "market dev keys register",
            {
                "key": Known("key"),
                "purpose": Asked(Fixed("production")),
                "label": Asked(Known("key_label")),
            },
            explain="Asks the market for a challenge, checks it names this market, signs it "
            "with your key, and registers the public key, confirmed with your password (and a "
            "code). Only production keys sign builds you upload.",
        ),
        Step(
            "keys",
            "Your registered keys",
            "market dev keys list",
            {"all": Fixed(True)},
            choose=Choose(
                remember={},
                columns=("label", "purpose", "state", "uploads", "key_id", "id"),
            ),
        ),
        Step(
            "proof",
            "Sign a challenge by hand (fallback)",
            "market dev keys proof",
            {
                "key": Known("key"),
                "challenge": Asked(label="The challenge the market's console shows"),
            },
            explain="Only when registering here does not work: paste the proof this prints and "
            "your public key into the market's console. Check that the market and developer id "
            "it names are yours first.",
            optional=True,
        ),
    ),
)


# --- publish a version ----------------------------------------------------------------------------

_RELEASE = {"release_id": Known("release")}
"""The build chosen in My plugins: known for this run only, never kept for a folder."""
_UPLOADED = {"release_id": Known("uploaded_release")}
"""The build Publish uploaded from this folder, kept so its market check can be resumed."""

PUBLISH = Flow(
    key="publish",
    title="Publish a version",
    summary="validate, pack, upload, follow the market check, submit for review",
    resume="check",
    resume_while="uploaded_release_state",
    steps=(
        Step(
            "folder",
            "Plugin folder",
            None,
            {
                "folder": Asked(
                    Known("folder"), label="Plugin folder (holds manifest.json)", kind="directory"
                )
            },
            remember={"folder": "folder"},
        ),
        Step(
            "validate",
            "Validate",
            "validate",
            {
                "target": Known("folder"),
                "spa_dir": Asked(Known("spa_dir"), when="has_spa", only_when_missing=True),
            },
            explain="Checks the source as EpicStaff and the market would, the built app too.",
        ),
        Step(
            "pack",
            "Pack",
            "pack",
            {
                "source": Known("folder"),
                "spa_dir": Asked(Known("spa_dir"), when="has_spa", only_when_missing=True),
                "key": Asked(
                    Known("key"), label="Secret key to sign with (.key)", only_when_missing=True
                ),
                "out": Asked(Known("package")),
                "download_wheels": Known("download_wheels"),
                "local_wheels": Asked(
                    Known("local_wheel"),
                    label="The epicstaff-plugin wheel (.whl) to pin in the backend's lock",
                    when="needs_local_wheel",
                    only_when_missing=True,
                ),
            },
            explain="Packs and signs the plugin on this computer, then verifies the package as "
            "EpicStaff would install it.",
            remember={"package_built": "path"},
            then="verify",
        ),
        Step(
            "verify",
            "Verify the package",
            "verify",
            {"package": FromStep("pack", "path")},
            inner=True,
        ),
        Step(
            "upload",
            "Upload",
            "market dev upload",
            {"package": Asked(Known("package_built"), only_when_missing=True)},
            explain="Sends the signed package to the market, where it becomes a build.",
            remember={"uploaded_release": "release_id", "uploaded_release_state": "state"},
        ),
        Step(
            "check",
            "Market check",
            "market dev builds status",
            _UPLOADED,
            explain="The market verifies the package and runs its checks. This follows it until "
            "it is ready, failed or rejected; leave and come back to it any time.",
            remember={"uploaded_release_state": "state"},
            watch=Watch(field="state", waiting=PASSING_STATES, refused=REFUSED_STATES),
            views=("findings", "permissions", "log"),
        ),
        Step("findings", "Findings", "market dev builds findings", _UPLOADED, inner=True),
        Step("permissions", "Permissions", "market dev builds permissions", _UPLOADED, inner=True),
        Step("log", "Market check log", "market dev builds log", _UPLOADED, inner=True),
        Step(
            "submit",
            "Submit for review",
            "market dev builds submit",
            _UPLOADED,
            confirm="Submit this build for review? A person at the market reviews it.",
            sets={"uploaded_release_state": "submitted"},
        ),
    ),
)


# --- my plugins -----------------------------------------------------------------------------------

_PLUGIN = {"plugin": Known("plugin")}


def _choose_plugin() -> Step:
    return Step(
        "plugins",
        "Choose a plugin",
        "market dev plugins list",
        explain="Your plugins in the market.",
        choose=Choose(remember={"plugin": "id"}, columns=()),
    )


MY_PLUGINS = Flow(
    key="my-plugins",
    title="My plugins",
    summary="your plugins and their builds: status, findings, withdraw, deprecate",
    steps=(
        _choose_plugin(),
        Step("plugin", "The plugin's versions and builds", "market dev plugins show", _PLUGIN),
        Step(
            "builds",
            "Choose a build",
            "market dev builds list",
            {**_PLUGIN, "state": Asked()},
            choose=Choose(
                remember={"release": "release_id"},
                columns=("version", "state", "uploaded_at", "checks.verdict", "release_id"),
            ),
        ),
        Step(
            "status",
            "The build's status",
            "market dev builds status",
            _RELEASE,
            explain="Follows a build still in the market check; leave and come back any time.",
            watch=Watch(field="state", waiting=PASSING_STATES, refused=REFUSED_STATES),
            views=("findings", "permissions", "diff", "log"),
        ),
        Step("findings", "Findings", "market dev builds findings", _RELEASE, inner=True),
        Step("permissions", "Permissions", "market dev builds permissions", _RELEASE, inner=True),
        Step("diff", "What changed", "market dev builds diff", _RELEASE, inner=True),
        Step("log", "Market check log", "market dev builds log", _RELEASE, inner=True),
        Step(
            "submit",
            "Submit the build for review",
            "market dev builds submit",
            _RELEASE,
            confirm="Submit this build for review?",
            optional=True,
        ),
        Step(
            "withdraw",
            "Withdraw the build from review",
            "market dev builds withdraw",
            _RELEASE,
            confirm="Take this build out of review?",
            optional=True,
        ),
        Step(
            "deprecate",
            "Deprecate a published version",
            "market dev versions deprecate",
            {**_PLUGIN, "version": Asked(), "message": Asked()},
            explain="The Store shows the message to the version's users. A person's decision: "
            "with a token it waits for your approval.",
            optional=True,
        ),
        Step(
            "undeprecate",
            "Withdraw a version's deprecation",
            "market dev versions undeprecate",
            {**_PLUGIN, "version": Asked()},
            optional=True,
        ),
    ),
)


# --- store listing ---------------------------------------------------------------------------------

STORE_LISTING = Flow(
    key="store-listing",
    title="Store listing",
    summary="your plugin's Store page: its draft, images, review, and whether it is listed",
    steps=(
        _choose_plugin(),
        Step(
            "show",
            "The Store page",
            "market dev listing show",
            _PLUGIN,
            explain="What is published, the draft, and what is in review. Images are listed "
            "with their SHA-256.",
        ),
        Step(
            "draft",
            "Save the draft from a file",
            "market dev listing draft",
            {**_PLUGIN, "file": Asked()},
            explain="A JSON file holding the draft's content, as the Store page shows it under "
            "draft.",
        ),
        Step(
            "media-add",
            "Add an image",
            "market dev listing media add",
            {**_PLUGIN, "file": Asked(), "kind": Asked(Fixed("screenshot"))},
            optional=True,
        ),
        Step(
            "media-delete",
            "Delete an image",
            "market dev listing media delete",
            {**_PLUGIN, "sha256": Asked()},
            confirm="Delete this image from the page?",
            optional=True,
        ),
        Step(
            "discard",
            "Discard the draft",
            "market dev listing discard",
            _PLUGIN,
            confirm="Discard the draft? What is published stays.",
            optional=True,
        ),
        Step(
            "submit",
            "Submit the draft for review",
            "market dev listing submit",
            _PLUGIN,
            confirm="Submit the draft for review?",
        ),
        Step(
            "list",
            "Show the plugin in the Store",
            "market dev listing listed",
            {**_PLUGIN, "on": Fixed(True)},
            explain="A person's decision: with a token it waits for your approval.",
            optional=True,
        ),
        Step(
            "unlist",
            "Hide the plugin from the Store",
            "market dev listing listed",
            {**_PLUGIN, "off": Fixed(True)},
            confirm="Hide this plugin from the Store?",
            optional=True,
        ),
    ),
)


# --- admin review queue ----------------------------------------------------------------------------

_REVIEWED = {"release_id": Known("review_release")}

ADMIN_REVIEW = Flow(
    key="admin-review",
    title="Admin review queue",
    summary="the releases waiting for review: read them, then approve or reject",
    steps=(
        Step(
            "queue",
            "Choose a release to review",
            "market admin releases list",
            {"state": Asked(Fixed("in_review"))},
            explain="The review queue first. Choose a release to read it.",
            choose=Choose(
                remember={"review_release": "id"},
                columns=("plugin_id", "version", "state", "updated_at", "review_reasons", "id"),
            ),
        ),
        Step(
            "show",
            "The release",
            "market admin releases show",
            _REVIEWED,
            explain="Its state, checks and why it is in review. Read its findings, what it asks "
            "for, what changed and its files before you decide.",
            views=("findings", "permissions", "diff", "files", "log"),
        ),
        Step("findings", "Findings", "market admin releases findings", _REVIEWED, inner=True),
        Step(
            "permissions",
            "What it asks for",
            "market admin releases permissions",
            _REVIEWED,
            inner=True,
        ),
        Step("diff", "What changed", "market admin releases diff", _REVIEWED, inner=True),
        Step("files", "Files", "market admin releases files", _REVIEWED, inner=True),
        Step("log", "Market check log", "market admin releases log", _REVIEWED, inner=True),
        Step(
            "approve",
            "Approve and publish",
            "market admin releases approve",
            {**_REVIEWED, "allow_similar": Asked()},
            explain="Asks for your password and a two-factor code. The release is published.",
            confirm="Approve this release? It is published.",
        ),
        Step(
            "reject",
            "Reject",
            "market admin releases reject",
            {**_REVIEWED, "reason": Asked(label="Why (shown to the developer)")},
            explain="Asks for your password and a two-factor code. Final: the developer "
            "uploads a new build.",
            confirm="Reject this release? This is final.",
            optional=True,
        ),
    ),
)


FLOWS: tuple[Flow, ...] = (
    SIGN_IN,
    SIGNING_KEY,
    PUBLISH,
    MY_PLUGINS,
    STORE_LISTING,
    ACCOUNT,
    ADMIN_REVIEW,
)


def flow(key: str) -> Flow:
    for candidate in FLOWS:
        if candidate.key == key:
            return candidate
    raise KeyError(f"no flow {key}")
