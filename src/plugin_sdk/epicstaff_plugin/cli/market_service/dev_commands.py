"""`market dev ...`: a developer's plugins, builds, signing keys, tokens and Store pages on a
market service. Not to be confused with `epicstaff-plugin dev`, which runs a plugin's backend on
this machine.

A token reaches what its scopes name (`plugins`, `builds`, `listing`, each `read` or `write`;
`listing:request` asks for the listed switch and deprecations). Keys and tokens are your personal
sign-in's only, and so is removing a plugin: a decision the market takes from the CLI only with
your password and a two-factor code, and never from a token (no token may even ask for it).

A developer's Store page is reviewed with the plugin's next version (`version_commands`); the
plugin ids you hold, removed ones too, count toward the market's limit (`plugin-ids list` says
how many).

A version (`2.1.0`) is what the Store shows; a build is one upload of it, numbered by the market
(`version_commands`). `builds submit` and `builds withdraw` are kept as a shortcut to
`versions submit` and `versions withdraw`.
"""

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.command_info import ALWAYS, describe_as
from epicstaff_plugin.cli.keys import read_secret_key
from epicstaff_plugin.cli.market_key_proof import market_key_proof
from epicstaff_plugin.cli.market_service import (
    columns,
    listing_commands,
    release_views,
    uploads,
    version_commands,
)
from epicstaff_plugin.cli.market_service.call import (
    DEFAULT_WAIT_MINUTES,
    Call,
    group,
    leaf,
    profile_argument,
    wait_minutes,
)
from epicstaff_plugin.cli.market_service.client import MarketError, segment
from epicstaff_plugin.cli.market_service.profiles import (
    CredentialsError,
    Profile,
    now_text,
    parse_secret,
    store_profile,
)
from epicstaff_plugin.cli.market_service.render import shown
from epicstaff_plugin.cli.output import (
    EXIT_INVALID,
    EXIT_NOT_PERMITTED,
    CommandError,
    Output,
    UsageError,
    add_output_options,
)
from epicstaff_plugin.cli.prompts import FILE, TEXT, only_package_here, prompted
from epicstaff_plugin.signing import parse_key_proof_challenge, sign_key_proof

DEVELOPER_SCOPES = (
    "plugins:read",
    "plugins:write",
    "builds:read",
    "builds:write",
    "listing:read",
    "listing:write",
    "listing:request",
)
KEY_PURPOSES = ("production", "development")
BUILD_STATES = (
    "verifying",
    "checking",
    "ready",
    "in_review",
    "approved",
    "published",
    "failed",
    "rejected",
)
MAX_TOKEN_DAYS = 365
MAX_RESTRICTED_PLUGINS = 25
WHY_KEY = "registering a signing key needs your password and a code"
WHY_TOKEN = "creating a token needs your password and a code"
WHY_REMOVE = "removing a plugin needs your password and a two-factor code"
REMOVAL_REFUSALS = {
    "version_in_review": "a version of it is in review: withdraw it first with "
    "`market dev versions withdraw`, or wait for the review",
    "page_in_review": "a change of its Store page is in review: wait for the review first",
    "already_removed": "it is removed already",
    "two_factor_required_for_cli_decisions": "removing a plugin from the CLI needs two-factor "
    "sign-in on your account: turn it on with `market account two-factor enable`, or remove it "
    "in the console",
    "confirmation_failed": "the password or the code was not accepted",
    "plugin_id_mismatch": "the market did not accept the id typed",
}
RELEASES = "/developer/releases"


def register(market_commands: argparse._SubParsersAction) -> None:
    dev = group(
        market_commands,
        "dev",
        "a developer's plugins, builds, keys, tokens and Store pages on a market service (not "
        "`epicstaff-plugin dev`, which runs a backend on this machine)",
        dest="dev_command",
    )

    plugins = group(dev, "plugins", "your plugins", dest="plugins_command")
    leaf(plugins, "list", "list your plugins", lambda call: call.get("/developer/plugins"))
    _plugin(leaf(plugins, "show", "show a plugin's App page: versions, builds", plugin_show))
    _plugin(
        leaf(
            plugins,
            "remove",
            "remove a plugin from the market: you type its id again, then your password and "
            "two-factor code; never with a token. Installed copies keep working; the id stays "
            "yours and counts toward your limit of plugin ids",
            plugin_remove,
            person=ALWAYS,
            data=("id", "removed_at"),
        )
    )

    plugin_ids = group(dev, "plugin-ids", "your registered plugin ids", dest="plugin_ids_command")
    leaf(
        plugin_ids,
        "list",
        "list the plugin ids registered to you, and how many of the market's limit you hold "
        "(removed ids count)",
        plugin_ids_list,
        data=("results: {id, registered_at, current_version}", "held", "limit"),
    )
    register_id = leaf(plugin_ids, "register", "register a plugin id to you", plugin_ids_register)
    register_id.add_argument("plugin", metavar="ID", help="the manifest's id")

    releases = group(dev, "releases", "your releases across plugins", dest="releases_command")
    releases_list = leaf(
        releases,
        "list",
        "list your releases",
        releases_list_command,
        paged=True,
        columns=columns.RELEASES,
    )
    releases_list.add_argument("--state", choices=BUILD_STATES, help="only this state")

    upload = leaf(
        dev,
        "upload",
        "upload a package you built and signed as a build",
        uploads.upload,
        data=(
            "release_id",
            "state",
            "status_url",
            "with --wait: the build's status (state, failure, checks, review, published_at)",
        ),
    )
    prompted(
        upload.add_argument(
            "package", type=Path, metavar="PACKAGE", help="the signed .esplugin file"
        ),
        "Package file (.esplugin)",
        FILE,
        default=only_package_here,
    )
    upload.add_argument(
        "--repository",
        metavar="URL",
        help="https:// repository you built from, published as declared (needs --commit)",
    )
    upload.add_argument("--commit", metavar="SHA", help="the commit of --repository you built from")
    upload.add_argument(
        "--wait",
        action="store_true",
        help="wait until the build's checks finish: ready to submit, failed or rejected",
    )
    upload.add_argument(
        "--wait-timeout",
        type=wait_minutes,
        metavar="MINUTES",
        default=DEFAULT_WAIT_MINUTES,
        help=f"stop waiting after this many minutes, exit 3 (default: {DEFAULT_WAIT_MINUTES})",
    )

    builds = group(
        dev,
        "builds",
        "your builds, the uploads of your versions: read, follow",
        dest="builds_command",
    )
    builds_list = _plugin(
        leaf(
            builds,
            "list",
            "list a plugin's builds",
            builds_list_command,
            paged=True,
            columns=columns.BUILDS,
        )
    )
    builds_list.add_argument("--state", choices=BUILD_STATES, help="only this state")
    release_views.register(builds, RELEASES, "build")
    status = leaf(
        builds, "status", "show an upload's state, as `upload --wait` does", uploads.status
    )
    status.add_argument("release_id", metavar="ID", help="the build's release id")
    for name, help_text in (
        ("submit", "deprecated, use `versions submit`: submit a ready build for review"),
        ("withdraw", "deprecated, use `versions withdraw`: take a build out of review"),
    ):
        command = leaf(builds, name, help_text, build_action)
        command.add_argument("release_id", metavar="ID", help="the build's release id")
        command.set_defaults(build_action=name)

    keys = group(dev, "keys", "your signing keys", dest="keys_command")
    leaf(
        keys,
        "list",
        "list your signing keys",
        lambda call: call.list("/developer/keys"),
        paged=True,
        columns=columns.KEYS,
    )
    key_uploads = leaf(
        keys,
        "uploads",
        "list the uploads a key signed",
        key_uploads_command,
        paged=True,
        columns=columns.UPLOADS,
    )
    key_uploads.add_argument("key_id", metavar="ID", help="the key's id")
    key_register = leaf(
        keys,
        "register",
        "register a public key: asks the market for a challenge, signs it with your secret key "
        "and confirms with your password and code",
        keys_register,
        person=ALWAYS,
    )
    prompted(
        key_register.add_argument(
            "--key", type=Path, required=True, help="unencrypted minisign secret key to register"
        ),
        "Secret key file",
        FILE,
    )
    prompted(
        key_register.add_argument(
            "--purpose",
            choices=KEY_PURPOSES,
            required=True,
            help="production keys sign builds you submit; development keys are refused for uploads",
        ),
        "Purpose",
        default="production",
    )
    prompted(
        key_register.add_argument("--label", required=True, help="the key's name in your key list"),
        "Label (the key's name in your key list)",
        TEXT,
    )
    key_proof = keys.add_parser(
        "proof",
        help="sign a market's key-proof challenge offline, to paste into the console",
        description="sign a market's key-proof challenge offline, to paste into the console",
    )
    key_proof.add_argument(
        "--key", type=Path, required=True, help="unencrypted minisign secret key to register"
    )
    challenge = key_proof.add_mutually_exclusive_group(required=True)
    challenge.add_argument(
        "--challenge-file", type=Path, metavar="FILE", help="file holding the market's challenge"
    )
    challenge.add_argument(
        "--challenge",
        metavar="TEXT",
        help="the challenge itself, or - to read it from standard input",
    )
    add_output_options(key_proof)
    describe_as(
        key_proof, data=("proof", "origin", "developer", "key_id", "fingerprint", "public_key")
    )
    key_proof.set_defaults(local_handler=key_proof_handler)
    key_revoke = leaf(keys, "revoke", "revoke one of your signing keys", key_revoke_command)
    key_revoke.add_argument("key_id", metavar="ID", help="the key's id")
    key_revoke.add_argument("--reason", help="why, kept with the revocation")

    tokens = group(dev, "tokens", "your developer API tokens", dest="tokens_command")
    leaf(
        tokens,
        "list",
        "list your tokens (never their secrets)",
        lambda call: call.list("/developer/tokens"),
        paged=True,
        columns=columns.DEVELOPER_TOKENS,
    )
    token_create = leaf(
        tokens,
        "create",
        "create a developer API token, confirmed with your password and code; shown once",
        tokens_create,
        person=ALWAYS,
    )
    add_token_options(token_create, DEVELOPER_SCOPES, MAX_TOKEN_DAYS)
    token_create.add_argument(
        "--plugin",
        action="append",
        dest="plugins",
        metavar="ID",
        help=f"restrict the token to this plugin id; repeat for more (at most "
        f"{MAX_RESTRICTED_PLUGINS}; default: every plugin of yours)",
    )
    token_revoke = leaf(tokens, "revoke", "revoke one of your tokens", token_revoke_command)
    token_revoke.add_argument("token_id", metavar="ID", help="the token's id")
    token_revoke.add_argument("--reason", help="why, kept with the revocation")

    listing = group(dev, "listing", "your plugins' Store pages", dest="listing_command")
    versions = group(
        dev,
        "versions",
        "your plugins' versions: create, choose a build, submit, deprecate",
        dest="versions_command",
    )
    version_commands.register(versions)
    listing_commands.register(listing, versions, "/developer/plugins", human_only=True, reads=True)


def add_token_options(
    parser: argparse.ArgumentParser, scopes: tuple[str, ...], max_days: int
) -> None:
    prompted(
        parser.add_argument(
            "--label", required=True, help="the token's name, such as the machine it is for"
        ),
        "Label (such as the machine the token is for)",
        TEXT,
    )
    parser.add_argument(
        "--days",
        type=int,
        metavar="N",
        help=f"how long it lasts, 1-{max_days} days (default: the market's)",
    )
    parser.add_argument(
        "--scope",
        action="append",
        dest="scopes",
        required=True,
        choices=scopes,
        metavar="AREA:LEVEL",
        help="what the token may do; repeat for more: " + ", ".join(scopes),
    )
    parser.add_argument(
        "--save-as",
        type=profile_argument,
        metavar="PROFILE",
        help="keep the token here as this profile instead of printing it",
    )


def _plugin(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
    return parser


def plugin_show(call: Call) -> Any:
    return call.get(f"/developer/plugins/{segment(call.arguments.plugin)}")


def plugin_ids_list(call: Call) -> Any:
    answer = call.get("/developer/plugin-ids")
    note = held_ids_note(answer)
    if note is not None:
        call.output.note(note)
    return answer


def held_ids_note(answer: Any) -> str | None:
    """`you hold 3 of 25 plugin ids (removed ones count)`, from the market's `held` and `limit`.
    A market older than counting removed ids sends no `held`: the ids listed are what it counts,
    and the note does not speak of removed ones. None without a `limit`."""
    if not isinstance(answer, dict):
        return None
    limit = answer.get("limit")
    if not _is_count(limit):
        return None
    held = answer.get("held")
    if _is_count(held):
        return f"you hold {held} of {limit} plugin ids (removed ones count)"
    listed = answer.get("results")
    if not isinstance(listed, list):
        return None
    return f"you hold {len(listed)} of {limit} plugin ids"


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def plugin_ids_register(call: Call) -> Any:
    try:
        return call.send("POST", "/developer/plugin-ids", {"id": call.arguments.plugin})
    except MarketError as error:
        if error.code == "too_many_plugin_ids":
            message = (
                f"{error}: every id you hold counts, removed ones too; see them with `market dev "
                "plugin-ids list`"
            )
            error.args = (message,)
        raise


def releases_list_command(call: Call) -> Any:
    return call.list(RELEASES, {"state": call.arguments.state})


def builds_list_command(call: Call) -> Any:
    return call.list(
        f"/developer/plugins/{segment(call.arguments.plugin)}/builds",
        {"state": call.arguments.state},
    )


def plugin_remove(call: Call) -> Any:
    """Remove a plugin: a person types its id again, refused here when it differs, then confirms
    with their password and a two-factor code, as for an administrator's decision. Only a CLI
    session may; a token never, so it is refused before anything is asked or sent."""
    plugin = call.arguments.plugin
    if not call.credential.is_session:
        raise CommandError(
            "a token can never remove a plugin: a person signed in with `epicstaff-plugin market "
            "login` runs this command",
            code="personal_sign_in_required",
            exit_code=EXIT_NOT_PERMITTED,
            details={"command": call.terminal.command_line(for_another_credential=True)},
        )
    typed = call.terminal.text(f"Type the plugin id ({plugin}) to remove it: ", why=WHY_REMOVE)
    if typed.strip() != plugin:
        raise CommandError(
            f"the id typed is not {plugin}; nothing was removed",
            code="plugin_id_mismatch",
            exit_code=EXIT_INVALID,
        )
    path = f"/developer/plugins/{segment(plugin)}/removal"
    try:
        return call.decide("POST", path, {"plugin_id": plugin}, confirm=True, why=WHY_REMOVE)
    except MarketError as error:
        reason = REMOVAL_REFUSALS.get(error.code)
        if reason is not None:
            error.args = (f"{plugin} was not removed: {reason}",)
        raise


def build_action(call: Call) -> Any:
    action = call.arguments.build_action
    call.output.note(
        f"note: `market dev builds {action}` is deprecated: use `market dev versions {action} "
        "<plugin> <version>`"
    )
    release = segment(call.arguments.release_id)
    try:
        answer = call.send("POST", f"{RELEASES}/{release}/{action}")
    except MarketError as error:
        version_commands.explain_unreleased_version(error, None)
        raise
    if action == "submit":
        call.output.hint(
            uploads.market_command(call, f"market dev builds status {call.arguments.release_id}")
        )
    return answer


def key_proof_handler(arguments: argparse.Namespace) -> Callable[[Output], Any]:
    """`market dev keys proof`: works on this machine alone, so it is not a market `Call`."""
    return lambda output: market_key_proof(
        arguments.key, arguments.challenge_file, arguments.challenge, output
    )


def key_uploads_command(call: Call) -> Any:
    return call.list(f"/developer/keys/{segment(call.arguments.key_id)}/uploads")


def keys_register(call: Call) -> Any:
    call.require_session(WHY_KEY)
    secret_key = read_secret_key(call.arguments.key)
    answer = call.send("POST", "/developer/keys/challenge")
    text = answer.get("challenge") if isinstance(answer, dict) else None
    try:
        challenge = parse_key_proof_challenge(text if isinstance(text, str) else "")
    except ValueError as error:
        raise MarketError(f"the market's challenge: {error}", code="answer_invalid") from None
    # The proof is good for the market it names: never sign one naming another market.
    if challenge.origin != call.origin:
        raise MarketError(
            f"the challenge names the market {challenge.origin}, not {call.origin}; nothing was "
            "signed",
            code="challenge_mismatch",
        )
    public_key = secret_key.public_key
    call.output.note(
        f"signed the key proof for developer {shown(challenge.developer)} at {challenge.origin} "
        f"with key {public_key.display_id} ({public_key.fingerprint})"
    )
    body = {
        "public_key": public_key.to_text(),
        "label": call.arguments.label,
        "purpose": call.arguments.purpose,
        "proof": sign_key_proof(challenge, secret_key),
    }
    return call.confirmed("POST", "/developer/keys", body, why=WHY_KEY)


def key_revoke_command(call: Call) -> Any:
    return call.send(
        "POST",
        f"/developer/keys/{segment(call.arguments.key_id)}/revoke",
        {"reason": call.arguments.reason} if call.arguments.reason else {},
    )


def tokens_create(call: Call) -> Any:
    plugins = call.arguments.plugins
    if plugins is not None and not 1 <= len(plugins) <= MAX_RESTRICTED_PLUGINS:
        raise UsageError(f"--plugin is given 1-{MAX_RESTRICTED_PLUGINS} times")
    body: dict[str, Any] = {
        "label": call.arguments.label,
        "scopes": sorted(set(call.arguments.scopes)),
    }
    if plugins is not None:
        body["plugins"] = sorted(set(plugins))
    return create_token(call, "/developer/tokens", body, WHY_TOKEN)


def create_token(call: Call, path: str, body: dict[str, Any], why: str) -> Any:
    """Create a token (confirmed), then print it once, or keep it as `--save-as` names."""
    days = call.arguments.days
    if days is not None:
        body["expires_in_days"] = days
    save_as = call.arguments.save_as
    created = call.confirmed("POST", path, body, why=why)
    token = created.get("token") if isinstance(created, dict) else None
    if not isinstance(token, str):
        raise MarketError("the market's answer has no token", code="answer_invalid")
    if save_as is None:
        call.output.note("the token is shown once: keep it now")
        return created
    try:
        secret = parse_secret(token)
    except ValueError:
        raise MarketError("the market's answer has no token", code="answer_invalid") from None
    owner = call.credential.profile
    profile = Profile(
        name=save_as,
        kind=secret.kind,
        secret=secret,
        account_id=owner.account_id if owner else None,
        email=owner.email if owner else None,
        role=owner.role if owner else None,
        label=created.get("label") if isinstance(created.get("label"), str) else None,
        expires_at=created.get("expires_at")
        if isinstance(created.get("expires_at"), str)
        else None,
        saved_at=now_text(),
    )
    try:
        path_kept = store_profile(call.origin, profile, make_default=False)
    except CredentialsError as error:
        raise UsageError(f"{error}; the token was created: revoke it, it was not kept") from None
    call.output.note(f"kept the token as profile {save_as} in {path_kept}")
    return {key: value for key, value in created.items() if key != "token"} | {"saved_as": save_as}


def token_revoke_command(call: Call) -> Any:
    return call.send(
        "POST",
        f"/developer/tokens/{segment(call.arguments.token_id)}/revoke",
        {"reason": call.arguments.reason} if call.arguments.reason else {},
    )
