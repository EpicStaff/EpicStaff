"""`market admin ...`: a market administrator's review queue, moderation, developers,
administrators, Store pages, check exceptions, review policy, market access and API tokens.

Reading works with an admin token holding the area's `read` scope. Every decision (approve,
reject, revoke, block, ban, lift, invite, renames, setup links, resets, administrator changes,
check exceptions, the review policy, page decisions, market access, read tokens) is human-only:
from a CLI session it asks for your password and a code (two-factor sign-in must be on), and a
token with the area's `request` scope makes a pending action for you to approve.

Approving or rejecting an uploaded build names the submission you read and decide:
`--submission N`, the `submission.number` that `releases show` printed. It is never read at
decision time, which would decide whatever was submitted last, unseen. One its developer withdrew
and submitted again since is the market's 409 `submission_changed`. Whether a release is an
upload is not known here without a read, so the flag is optional: without it, the market refuses
an upload (`submission_required`, shown as exit 2 naming `releases show`) and decides a release
from a repository, which has no submission. A Store page change that went to review with a version is decided with
that version's release, not on its own (409 `page_goes_with_version`).
"""

import argparse
import json
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.command_info import ALWAYS
from epicstaff_plugin.cli.market_service import columns, listing_commands, release_views
from epicstaff_plugin.cli.market_service.call import (
    Call,
    group,
    leaf,
    positive_number,
    read_text_file,
)
from epicstaff_plugin.cli.market_service.client import MarketError, segment
from epicstaff_plugin.cli.market_service.dev_commands import add_token_options, create_token
from epicstaff_plugin.cli.market_service.release_views import add_out_options
from epicstaff_plugin.cli.output import EXIT_USAGE, CommandError, UsageError
from epicstaff_plugin.cli.prompts import FILE, prompted

ADMIN_SCOPES = (
    "plugins:read",
    "builds:read",
    "listing:read",
    "reviews:read",
    "reviews:request",
    "moderation:read",
    "moderation:request",
    "developers:read",
    "developers:request",
    "governance:read",
    "governance:request",
)
REVOCATION_CATEGORIES = ("security", "malicious", "broken", "policy", "legal", "other")
MARKET_ACCESS = ("public", "token")
MAX_ADMIN_TOKEN_DAYS = 90
MAX_POLICY_BYTES = 256 * 1024
WHY_DECISION = "an administrator's decision needs your password and a two-factor code"
WHY_TOKEN = "creating an admin token needs your password and a code"
SUBMISSION_REQUIRED = "submission_required"


def register(market_commands: argparse._SubParsersAction) -> None:
    admin = group(
        market_commands,
        "admin",
        "a market administrator's reviews, moderation, developers, administrators, Store pages, "
        "policy, market access and API tokens",
        dest="admin_command",
    )
    _releases(admin)
    _developers(admin)
    _moderation(admin)
    _plugins(admin)
    _admins(admin)
    _pages(admin)
    _check_exceptions(admin)
    _review_policy(admin)
    _market(admin)
    _tokens(admin)


def _decision(
    parent: argparse._SubParsersAction, name: str, help_text: str, path: str, method: str = "POST"
) -> argparse.ArgumentParser:
    """A human-only decision whose body is built from `decision_body` (set by the caller)."""
    parser = leaf(parent, name, help_text, decide, human_only=True)
    parser.set_defaults(decision_path=path, decision_method=method, decision_body=_no_body)
    return parser


def _no_body(call: Call) -> dict[str, Any]:
    return {}


def decide(call: Call) -> Any:
    arguments = call.arguments
    path = arguments.decision_path.format(
        **{
            key: segment(str(value))
            for key, value in vars(arguments).items()
            if isinstance(value, str | int)
        }
    )
    try:
        return call.decide(
            arguments.decision_method,
            path,
            arguments.decision_body(call),
            confirm=True,
            why=WHY_DECISION,
        )
    except MarketError as error:
        if error.code == SUBMISSION_REQUIRED:
            raise _submission_required(call) from None
        if error.code == "page_goes_with_version":
            message = (
                "this Store page change went to review with a version: decide it with that "
                "version's release, `market admin releases approve <release id>` or `reject` "
                "(`market admin releases list --state in_review` lists them)"
            )
            error.args = (message,)
        elif error.code == "submission_changed":
            release = getattr(arguments, "release_id", "<release id>")
            message = (
                f"{error}: read it again with `market admin releases show {release}` before "
                "deciding"
            )
            error.args = (message,)
        raise


def _submission_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--submission",
        type=positive_number,
        metavar="N",
        help="the number of the uploaded build's submission you read and decide, as "
        "`releases show` prints it; required for an upload, none for a release from a "
        "repository",
    )


def _submission_required(call: Call) -> CommandError:
    release = getattr(call.arguments, "release_id", "<release id>")
    return CommandError(
        f"say which submission you decide: read it with `market admin releases show {release}`, "
        "then pass the submission number it shows (`--submission <n>`)",
        code=SUBMISSION_REQUIRED,
        exit_code=EXIT_USAGE,
        details={"command": f"epicstaff-plugin market admin releases show {release}"},
    )


def _submission_body(call: Call) -> dict[str, Any]:
    """`{submission: n}` as `--submission` gives it, else nothing. Never read from the market:
    the number is the one the reviewer read."""
    number = call.arguments.submission
    return {} if number is None else {"submission": number}


def _reason_body(call: Call) -> dict[str, Any]:
    return {"reason": call.arguments.reason} if call.arguments.reason else {}


def _required_reason(parser: argparse.ArgumentParser, help_text: str = "why") -> None:
    parser.add_argument("--reason", required=True, help=help_text)


def _optional_reason(parser: argparse.ArgumentParser, help_text: str = "why") -> None:
    parser.add_argument("--reason", help=help_text)


def _restriction_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--revoke-category",
        choices=REVOCATION_CATEGORIES,
        help="also revoke what is published, in this category (needs --revoke-reason)",
    )
    parser.add_argument("--revoke-reason", help="why the published versions are revoked")


def _restriction_body(call: Call) -> dict[str, Any]:
    arguments = call.arguments
    body: dict[str, Any] = {"reason": arguments.reason}
    if (arguments.revoke_category is None) != (arguments.revoke_reason is None):
        raise UsageError("--revoke-category and --revoke-reason go together")
    if arguments.revoke_category is not None:
        body["revoke"] = {"category": arguments.revoke_category, "reason": arguments.revoke_reason}
    return body


def _category_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--category", choices=REVOCATION_CATEGORIES, required=True, help="what kind of problem"
    )
    parser.add_argument("--reason", required=True, help="why, shown to every SuperAdmin affected")


# ----- releases ------------------------------------------------------------------------------


def _releases(admin: argparse._SubParsersAction) -> None:
    releases = group(
        admin, "releases", "the review queue and every release", dest="releases_command"
    )
    listed = leaf(
        releases,
        "list",
        "list releases, the review queue first",
        releases_list,
        paged=True,
        columns=columns.RELEASES,
    )
    listed.add_argument("--state", metavar="STATE", help="only this state, such as in_review")
    release_views.register(releases, "/releases", "release")
    download = leaf(
        releases,
        "download",
        "save a release's unsigned package to a file: never unpacked, never run",
        release_download,
    )
    download.add_argument("release_id", metavar="ID", help="the release id")
    add_out_options(download, required=True)

    approve = _decision(
        releases, "approve", "approve a release: it is published", "/releases/{release_id}/approve"
    )
    approve.add_argument("release_id", metavar="ID", help="the release id")
    approve.add_argument(
        "--allow-similar",
        action="append",
        default=[],
        metavar="NAME",
        help="a look-alike plugin id the checks flagged that you allow; repeat for more",
    )
    _submission_option(approve)
    approve.set_defaults(
        decision_body=lambda call: (
            (
                {"allow_similar_ids": call.arguments.allow_similar}
                if call.arguments.allow_similar
                else {}
            )
            | _submission_body(call)
        )
    )

    reject = _decision(
        releases, "reject", "reject a release; final", "/releases/{release_id}/reject"
    )
    reject.add_argument("release_id", metavar="ID", help="the release id")
    _required_reason(reject, "why, shown to the developer")
    _submission_option(reject)
    reject.set_defaults(
        decision_body=lambda call: {"reason": call.arguments.reason} | _submission_body(call)
    )

    for name, suffix, help_text in (
        ("retry-checks", "checks/retry", "run a release's checks again"),
        ("requeue", "requeue", "put a release back in the build queue"),
    ):
        command = leaf(releases, name, help_text, release_operation)
        command.add_argument("release_id", metavar="ID", help="the release id")
        command.set_defaults(operation=suffix)

    revoke = _decision(
        releases,
        "revoke",
        "revoke a published release: EpicStaff refuses to install it",
        "/releases/{release_id}/revoke",
    )
    revoke.add_argument("release_id", metavar="ID", help="the release id")
    _category_options(revoke)
    revoke.add_argument("--replacement", metavar="VERSION", help="a version to update to instead")
    revoke.add_argument(
        "--confirm-version",
        metavar="VERSION",
        help="the release's version, as a check you name the right one (default: read from the market)",
    )
    revoke.set_defaults(decision_body=_revoke_release_body)


def releases_list(call: Call) -> Any:
    return call.list("/releases", {"state": call.arguments.state})


def release_download(call: Call) -> Any:
    out: Path = call.arguments.out
    size = call.client.download(
        f"/releases/{segment(call.arguments.release_id)}/package", out, force=call.arguments.force
    )
    call.output.note(f"wrote {out} ({size} bytes); it is data: do not unpack or run it here")
    return {"out": str(out), "bytes": size}


def release_operation(call: Call) -> Any:
    return call.send(
        "POST", f"/releases/{segment(call.arguments.release_id)}/{call.arguments.operation}"
    )


def _revoke_release_body(call: Call) -> dict[str, Any]:
    arguments = call.arguments
    version = arguments.confirm_version
    if version is None:
        detail = call.get(f"/releases/{segment(arguments.release_id)}")
        version = detail.get("version") if isinstance(detail, dict) else None
        if not isinstance(version, str):
            raise MarketError(
                "the market's answer has no version for the release", code="answer_invalid"
            )
    body: dict[str, Any] = {
        "category": arguments.category,
        "reason": arguments.reason,
        "confirm_version": version,
    }
    if arguments.replacement:
        body["replacement_version"] = arguments.replacement
    return body


# ----- developers ----------------------------------------------------------------------------


def _developers(admin: argparse._SubParsersAction) -> None:
    developers = group(admin, "developers", "developer accounts", dest="developers_command")
    listed = leaf(
        developers,
        "list",
        "list developers",
        developers_list,
        paged=True,
        columns=columns.DEVELOPERS,
    )
    listed.add_argument(
        "--status", metavar="STATUS", help="only this status, such as active or blocked"
    )
    listed.add_argument("--query", metavar="TEXT", help="e-mail or name containing this")
    for name, suffix, help_text in (
        ("show", "", "show a developer"),
        ("history", "/history", "list a developer's account events"),
    ):
        command = leaf(developers, name, help_text, developer_read)
        command.add_argument("developer_id", metavar="ID", help="the developer id")
        command.set_defaults(suffix=suffix)
    uploads = leaf(
        developers,
        "key-uploads",
        "list the uploads a developer's key signed",
        developer_key_uploads,
        paged=True,
        columns=columns.UPLOADS,
    )
    uploads.add_argument("developer_id", metavar="DEVELOPER", help="the developer id")
    uploads.add_argument("key_id", metavar="KEY", help="the key id")

    invite = _decision(
        developers, "invite", "invite a developer: prints their one-time setup link", "/developers"
    )
    invite.add_argument("--email", required=True, help="their e-mail address")
    invite.add_argument("--name", required=True, help="their display name")
    invite.set_defaults(
        decision_body=lambda call: {
            "email": call.arguments.email,
            "display_name": call.arguments.name,
        }
    )

    rename = _decision(
        developers,
        "rename",
        "change a developer's display name",
        "/developers/{developer_id}/display-name",
        "PUT",
    )
    rename.add_argument("developer_id", metavar="ID", help="the developer id")
    rename.add_argument("--name", required=True, help="their new display name")
    rename.set_defaults(decision_body=lambda call: {"display_name": call.arguments.name})

    for name, help_text in (
        ("setup-link", "issue a new one-time setup link for a developer who has not set up yet"),
        ("reset", "reset a developer's password and two-factor sign-in: prints a setup link"),
    ):
        command = _decision(developers, name, help_text, "/developers/{developer_id}/" + name)
        command.add_argument("developer_id", metavar="ID", help="the developer id")

    for name, help_text in (
        ("block", "block a developer"),
        ("unblock", "lift a developer's block"),
    ):
        command = _decision(developers, name, help_text, "/developers/{developer_id}/" + name)
        command.add_argument("developer_id", metavar="ID", help="the developer id")
        _optional_reason(command)
        command.set_defaults(decision_body=_reason_body)

    ban = _decision(developers, "ban", "ban a developer", "/developers/{developer_id}/ban")
    ban.add_argument("developer_id", metavar="ID", help="the developer id")
    _required_reason(ban)
    _restriction_options(ban)
    ban.set_defaults(decision_body=_restriction_body)

    unban = _decision(
        developers, "unban", "lift a developer's ban", "/developers/{developer_id}/unban"
    )
    unban.add_argument("developer_id", metavar="ID", help="the developer id")
    _required_reason(unban)
    unban.set_defaults(decision_body=lambda call: {"reason": call.arguments.reason})

    for name, path, help_text, credential, metavar, credential_help in (
        (
            "revoke-key",
            "/developers/{developer_id}/keys/{key_id}/revoke",
            "revoke a developer's signing key",
            "key_id",
            "KEY",
            "the key's id",
        ),
        (
            "revoke-token",
            "/developers/{developer_id}/tokens/{token_id}/revoke",
            "revoke a developer's API token",
            "token_id",
            "TOKEN",
            "the token's id",
        ),
    ):
        command = _decision(developers, name, help_text, path)
        command.add_argument("developer_id", metavar="DEVELOPER", help="the developer id")
        command.add_argument(credential, metavar=metavar, help=credential_help)
        _optional_reason(command)
        command.set_defaults(decision_body=_reason_body)

    releases = _decision(
        developers,
        "revoke-key-releases",
        "revoke every published release a developer's key signed",
        "/developers/{developer_id}/keys/{key_id}/revoke-releases",
    )
    releases.add_argument("developer_id", metavar="DEVELOPER", help="the developer id")
    releases.add_argument("key_id", metavar="KEY", help="the key id")
    _category_options(releases)
    releases.set_defaults(
        decision_body=lambda call: {
            "category": call.arguments.category,
            "reason": call.arguments.reason,
        }
    )


def developers_list(call: Call) -> Any:
    return call.list(
        "/developers", {"status": call.arguments.status, "query": call.arguments.query}
    )


def developer_read(call: Call) -> Any:
    return call.get(f"/developers/{segment(call.arguments.developer_id)}{call.arguments.suffix}")


def developer_key_uploads(call: Call) -> Any:
    developer = segment(call.arguments.developer_id)
    return call.list(f"/developers/{developer}/keys/{segment(call.arguments.key_id)}/uploads")


# ----- moderation and plugins ----------------------------------------------------------------


def _moderation(admin: argparse._SubParsersAction) -> None:
    moderation = group(
        admin, "moderation", "the moderation log and revocations", dest="moderation_command"
    )
    log = leaf(
        moderation,
        "log",
        "list moderation decisions, newest first",
        moderation_log,
        paged=True,
        columns=columns.MODERATION_LOG,
    )
    log.add_argument("--kind", metavar="KIND", help="only this kind of decision")
    leaf(
        moderation,
        "revocations",
        "list revoked releases",
        lambda call: call.list("/revocations"),
        paged=True,
    )


def moderation_log(call: Call) -> Any:
    return call.list("/moderation-log", {"kind": call.arguments.kind})


def _plugins(admin: argparse._SubParsersAction) -> None:
    plugins = group(
        admin, "plugins", "plugin ids, standing, blocks and revocations", dest="plugins_command"
    )
    leaf(
        plugins,
        "list",
        "list the registered plugin ids",
        lambda call: call.list("/plugins"),
        paged=True,
        columns=columns.PLUGIN_IDS,
    )
    standing = leaf(plugins, "standing", "show a plugin's blocks and revocations", plugin_standing)
    standing.add_argument("plugin", metavar="PLUGIN", help="the plugin id")

    block = _decision(
        plugins, "block", "block a plugin: no new release is accepted", "/plugins/{plugin}/block"
    )
    block.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
    _required_reason(block)
    _restriction_options(block)
    block.set_defaults(decision_body=_restriction_body)

    unblock = _decision(plugins, "unblock", "lift a plugin's block", "/plugins/{plugin}/unblock")
    unblock.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
    _required_reason(unblock)
    unblock.set_defaults(decision_body=lambda call: {"reason": call.arguments.reason})

    revoke = _decision(
        plugins, "revoke", "revoke every published version of a plugin", "/plugins/{plugin}/revoke"
    )
    revoke.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
    _category_options(revoke)
    revoke.set_defaults(
        decision_body=lambda call: {
            "category": call.arguments.category,
            "reason": call.arguments.reason,
            "confirm_plugin": call.arguments.plugin,
        }
    )


def plugin_standing(call: Call) -> Any:
    return call.get(f"/plugins/{segment(call.arguments.plugin)}/standing")


# ----- administrators ------------------------------------------------------------------------


def _admins(admin: argparse._SubParsersAction) -> None:
    admins = group(admin, "admins", "the market's administrators", dest="admins_command")
    leaf(
        admins,
        "list",
        "list administrators",
        lambda call: call.get("/admins"),
        columns=columns.ADMINISTRATORS,
    )
    history = leaf(admins, "history", "list an administrator's account events", admin_history)
    history.add_argument("admin_id", metavar="ID", help="the administrator's id")

    add = _decision(
        admins, "add", "add an administrator: prints their one-time setup link", "/admins"
    )
    add.add_argument("--email", required=True, help="their e-mail address")
    add.set_defaults(decision_body=lambda call: {"email": call.arguments.email})
    remove = _decision(
        admins,
        "remove",
        "remove an administrator; their tokens are revoked",
        "/admins/{admin_id}",
        "DELETE",
    )
    remove.add_argument("admin_id", metavar="ID", help="the administrator's id")
    for name, help_text in (
        ("restore", "restore a removed administrator"),
        ("setup-link", "issue a new one-time setup link for an administrator"),
    ):
        command = _decision(admins, name, help_text, "/admins/{admin_id}/" + name)
        command.add_argument("admin_id", metavar="ID", help="the administrator's id")


def admin_history(call: Call) -> Any:
    return call.get(f"/admins/{segment(call.arguments.admin_id)}/history")


# ----- Store pages ---------------------------------------------------------------------------


def _pages(admin: argparse._SubParsersAction) -> None:
    pages = group(
        admin,
        "pages",
        "Store page reviews, and the pages of market-owned plugins",
        dest="pages_command",
    )
    leaf(
        pages,
        "queue",
        "list the pages waiting for review",
        lambda call: call.list("/page-reviews"),
        paged=True,
    )
    show = leaf(pages, "show", "show a plugin's Store page", page_show)
    show.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
    history = leaf(pages, "history", "list a page's revisions", page_history, paged=True)
    history.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
    for name, help_text in (
        ("approve", "approve a page revision: it is published in the Store"),
        ("reject", "reject a page revision"),
    ):
        command = _decision(
            pages, name, help_text, "/plugins/{plugin}/listing/revisions/{number}/" + name
        )
        command.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
        command.add_argument(
            "number", type=positive_number, metavar="N", help="the revision number"
        )
        command.add_argument(
            "--revision",
            type=int,
            metavar="N",
            help="the listing revision you saw (default: read it from the market first)",
        )
        if name == "reject":
            _optional_reason(command, "why, shown to the developer")
        command.set_defaults(decision_body=_page_decision_body)
    versions = group(
        admin, "versions", "deprecate versions of market-owned plugins", dest="versions_command"
    )
    listing_commands.register(pages, versions, "/plugins", human_only=False, reads=False)


def page_show(call: Call) -> Any:
    return call.get(f"/plugins/{segment(call.arguments.plugin)}/listing")


def page_history(call: Call) -> Any:
    return call.list(f"/plugins/{segment(call.arguments.plugin)}/listing/history")


def _page_decision_body(call: Call) -> dict[str, Any]:
    revision = call.arguments.revision
    if revision is None:
        overview = call.get(f"/plugins/{segment(call.arguments.plugin)}/listing")
        revision = overview.get("revision") if isinstance(overview, dict) else None
        if not isinstance(revision, int) or isinstance(revision, bool):
            raise MarketError("the market's answer has no listing revision", code="answer_invalid")
    body: dict[str, Any] = {"revision": revision}
    reason = getattr(call.arguments, "reason", None)
    if reason:
        body["reason"] = reason
    return body


# ----- check exceptions and review policy ----------------------------------------------------


def _check_exceptions(admin: argparse._SubParsersAction) -> None:
    exceptions = group(
        admin, "check-exceptions", "findings allowed despite a check", dest="exceptions_command"
    )
    leaf(
        exceptions,
        "list",
        "list check exceptions",
        lambda call: call.list("/check-exceptions"),
        paged=True,
        columns=columns.CHECK_EXCEPTIONS,
    )
    add = _decision(
        exceptions, "add", "allow one finding of a release's checks", "/check-exceptions"
    )
    add.add_argument("--release", required=True, metavar="ID", help="the release id")
    add.add_argument(
        "--finding", required=True, type=positive_number, metavar="N", help="the finding's number"
    )
    _required_reason(add)
    add.set_defaults(
        decision_body=lambda call: {
            "release_id": call.arguments.release,
            "finding_number": call.arguments.finding,
            "reason": call.arguments.reason,
        }
    )
    revoke = _decision(
        exceptions,
        "revoke",
        "revoke a check exception",
        "/check-exceptions/{exception_id}",
        "DELETE",
    )
    revoke.add_argument("exception_id", metavar="ID", help="the exception's id")


def _review_policy(admin: argparse._SubParsersAction) -> None:
    policy = group(admin, "review-policy", "which releases a person reviews", dest="policy_command")
    leaf(policy, "show", "show the review policy", lambda call: call.get("/review-policy"))
    leaf(
        policy,
        "history",
        "list the policy's versions",
        lambda call: call.list("/review-policy/history"),
        paged=True,
    )
    change = _decision(
        policy, "set", "change the review policy from a JSON file", "/review-policy", "PUT"
    )
    prompted(
        change.add_argument(
            "--file",
            type=Path,
            required=True,
            metavar="FILE",
            help='JSON file: {"rules": {...}, "blocked_licences": [...]}, as `show` prints them',
        ),
        "Review policy file (JSON)",
        FILE,
    )
    _required_reason(change, "why, kept with the new version")
    change.add_argument(
        "--expected-version",
        type=positive_number,
        metavar="N",
        help="the version you changed (default: read it from the market first)",
    )
    change.set_defaults(decision_body=_policy_body)


def _policy_body(call: Call) -> dict[str, Any]:
    text = read_text_file(call.arguments.file, "the policy", limit=MAX_POLICY_BYTES)
    try:
        policy = json.loads(text)
    except json.JSONDecodeError as error:
        raise UsageError(f"the policy {call.arguments.file} is not JSON: {error}") from None
    if not isinstance(policy, dict) or "rules" not in policy or "blocked_licences" not in policy:
        raise UsageError(f"the policy {call.arguments.file} needs rules and blocked_licences")
    version = call.arguments.expected_version
    if version is None:
        current = call.get("/review-policy")
        version = current.get("version") if isinstance(current, dict) else None
        if not isinstance(version, int) or isinstance(version, bool):
            raise MarketError("the market's answer has no policy version", code="answer_invalid")
    return {
        "expected_version": version,
        "rules": policy["rules"],
        "blocked_licences": policy["blocked_licences"],
        "reason": call.arguments.reason,
    }


# ----- market access, read tokens, admin tokens ----------------------------------------------


def _market(admin: argparse._SubParsersAction) -> None:
    market = group(
        admin, "market", "the market's overview and who may read it", dest="admin_market_command"
    )
    leaf(market, "show", "show the market's overview", lambda call: call.get("/market"))
    access = _decision(market, "access", "switch who may read the market", "/market/access", "PUT")
    access.add_argument("mode", choices=MARKET_ACCESS, help="public: anyone; token: a read token")
    access.set_defaults(decision_body=lambda call: {"mode": call.arguments.mode})

    read_tokens = group(
        admin, "read-tokens", "the market's read tokens", dest="read_tokens_command"
    )
    leaf(
        read_tokens,
        "list",
        "list read tokens (labels and tails only)",
        lambda call: call.get("/market/read-tokens"),
        columns=columns.READ_TOKENS,
    )
    create = _decision(
        read_tokens, "create", "create a read token; shown once", "/market/read-tokens"
    )
    create.add_argument("--label", required=True, help="the token's name")
    create.set_defaults(decision_body=lambda call: {"label": call.arguments.label})
    rename = leaf(read_tokens, "rename", "rename a read token", read_token_rename)
    rename.add_argument("token_id", metavar="ID", help="the read token's id")
    rename.add_argument("--label", required=True, help="the new name")
    revoke = _decision(
        read_tokens, "revoke", "revoke a read token", "/market/read-tokens/{token_id}/revoke"
    )
    revoke.add_argument("token_id", metavar="ID", help="the read token's id")
    revoke.add_argument("--note", help="why, kept with the revocation")
    revoke.set_defaults(
        decision_body=lambda call: {"note": call.arguments.note} if call.arguments.note else {}
    )


def read_token_rename(call: Call) -> Any:
    return call.send(
        "PATCH",
        f"/market/read-tokens/{segment(call.arguments.token_id)}",
        {"label": call.arguments.label},
    )


def _tokens(admin: argparse._SubParsersAction) -> None:
    tokens = group(admin, "tokens", "your admin API tokens", dest="admin_tokens_command")
    leaf(
        tokens,
        "list",
        "list your admin tokens (never their secrets)",
        lambda call: call.get("/admin-tokens"),
        columns=columns.ADMIN_TOKENS,
    )
    create = leaf(
        tokens,
        "create",
        "create an admin API token, confirmed with your password and code; shown once",
        admin_token_create,
        person=ALWAYS,
    )
    add_token_options(create, ADMIN_SCOPES, MAX_ADMIN_TOKEN_DAYS)
    revoke = leaf(tokens, "revoke", "revoke one of your admin tokens", admin_token_revoke)
    revoke.add_argument("token_id", metavar="ID", help="the token's id")
    _optional_reason(revoke, "why, kept with the revocation")


def admin_token_create(call: Call) -> Any:
    body: dict[str, Any] = {
        "label": call.arguments.label,
        "scopes": sorted(set(call.arguments.scopes)),
    }
    return create_token(call, "/admin-tokens", body, WHY_TOKEN)


def admin_token_revoke(call: Call) -> Any:
    return call.send(
        "POST", f"/admin-tokens/{segment(call.arguments.token_id)}/revoke", _reason_body(call)
    )
