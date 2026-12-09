"""`market dev versions ...`: a plugin's versions, App Store style.

A *version* (`2.1.0`) is what users of the plugin see in the Store and install. A *build* is one
upload of a version's package: the market numbers the builds of each version, `2.1.0 (1)`,
`2.1.0 (2)`, ..., failed ones included, and a build that fails its checks spends nothing. A draft
version chooses one ready build; submitting the version sends that build for review; once it is
approved it is published as the version.

    GET    /developer/plugins/<id>                        `versions`, in progress first
    POST   /developer/plugins/<id>/versions               {name, release_id?, whats_new?}
    PUT    /developer/plugins/<id>/versions/<v>           {revision, whats_new?, release_id?|null}
    POST   /developer/plugins/<id>/versions/<v>/rename    {revision, name}
    DELETE /developer/plugins/<id>/versions/<v>?revision=<n>
    POST   /developer/plugins/<id>/versions/<v>/submit    {revision}
    POST   /developer/plugins/<id>/versions/<v>/withdraw  {revision}

Every change names the version's `revision`, which the command reads first unless `--revision`
is given; a version changed meanwhile is 409 `revision_conflict`, exit 1. (The deprecation
commands of the same group, `listing_commands`, name the Store page's revision instead.)

A plugin has at most one version that is not released yet (a draft, in review, approved or
rejected): creating another is the market's 409 `unreleased_version_exists`, whose `details.version`
names the one there is; the message says how to go on with it. A revoked version, or one that
can never be published (`cannot_be_published`), is final and does not count.

A developer's Store page is reviewed with the plugin's next version: submitting a version sends
the page's unsent draft too, and the version's `page` names that page revision (`{number, state}`,
null when none went with it). `show` and `submit` say so in a note.

A market older than versions answers the plugin without `versions`, and its router answers the
version routes `404 not_found` or `405`: these commands then end with `versions_unsupported`, and
`market dev builds submit` still submits a build. A version the plugin lacks is the market's own
`404 version_not_found`. A market older than pages going with versions answers a version without
`page`: no note is printed about it.
"""

import argparse
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.market_service import columns
from epicstaff_plugin.cli.market_service.call import (
    Call,
    Done,
    leaf,
    positive_number,
    read_text_file,
)
from epicstaff_plugin.cli.market_service.client import MarketError, segment
from epicstaff_plugin.cli.market_service.render import shown
from epicstaff_plugin.cli.market_service.uploads import market_command, release_id
from epicstaff_plugin.cli.output import EXIT_OK, UsageError
from epicstaff_plugin.contracts.market import MAX_CHANGELOG_LENGTH

PLUGINS = "/developer/plugins"
VERSIONS_UNSUPPORTED = "versions_unsupported"
UNRELEASED_VERSION_EXISTS = "unreleased_version_exists"
EDITABLE_STATES = frozenset({"draft", "rejected"})
"""The states of a version that is not submitted: its next submission sends the Store page's
unsent draft with it."""
VERSION_DATA = (
    "id",
    "name",
    (
        "state: draft, in_review, approved, released, rejected, revoked or cannot_be_published "
        "(a newer market may add states)"
    ),
    "channel",
    "whats_new",
    "revision",
    "build: {release_id, number, state} or null",
    "created_at, submitted_at, approved_at, published_at",
    "page: the Store page revision that went to review with it, {number, state}, or null",
    "rejection, deprecated, revoked",
    "permissions",
    "can: {submit, rename, delete, withdraw, deprecate, undeprecate}",
)


def register(versions: argparse._SubParsersAction) -> None:
    """Add the version commands to `market dev versions` (its deprecations are added by
    `listing_commands`)."""
    _plugin(
        leaf(
            versions,
            "list",
            "list a plugin's versions: those in progress first, then the released ones, newest "
            "first",
            list_versions,
            data=("count", "results: the versions, as `show` prints one"),
            columns=columns.VERSIONS,
        )
    )
    _version(
        leaf(
            versions,
            "show",
            "show a version: its state, build and What's new",
            show,
            data=VERSION_DATA,
        )
    )

    create = _version(
        leaf(
            versions,
            "create",
            "create a draft version, newer than every approved or released one; optionally "
            "with its build and What's new. A plugin has one unreleased version at a time",
            create_version,
            data=VERSION_DATA,
        ),
        help_text="the new version's name: SemVer without +build, such as 2.1.0",
    )
    create.add_argument(
        "--build",
        type=release_id,
        metavar="ID",
        help="the release id of a ready build of this version to choose",
    )
    _whats_new_options(create)

    change = _revisioned(
        _version(
            leaf(
                versions,
                "set",
                "change a draft version: choose its build, or edit its What's new",
                set_version,
                data=VERSION_DATA,
            )
        )
    )
    build = change.add_mutually_exclusive_group()
    build.add_argument(
        "--build",
        type=release_id,
        metavar="ID",
        help="the release id of a ready build of this version to choose",
    )
    build.add_argument("--no-build", action="store_true", help="clear the build chosen")
    _whats_new_options(change)

    rename = _revisioned(
        _version(
            leaf(
                versions,
                "rename",
                "rename a draft version; its build is cleared when it is not a build of the "
                "new name",
                rename_version,
                data=VERSION_DATA,
            )
        )
    )
    rename.add_argument("new_name", metavar="NEW_NAME", help="the version's new name")

    _revisioned(
        _version(leaf(versions, "delete", "delete a draft version; its builds stay", delete))
    )
    _revisioned(
        _version(
            leaf(
                versions,
                "submit",
                "submit a draft version, with its chosen build and the Store page's unsent draft, "
                "for review",
                submit,
                data=VERSION_DATA,
            )
        )
    )
    _revisioned(
        _version(
            leaf(
                versions,
                "withdraw",
                "take a version out of review: it is a draft again",
                withdraw,
                data=VERSION_DATA,
            )
        )
    )


def _plugin(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
    return parser


def _version(
    parser: argparse.ArgumentParser, *, help_text: str = "the version's name, such as 2.1.0"
) -> argparse.ArgumentParser:
    _plugin(parser).add_argument("version", metavar="VERSION", help=help_text)
    return parser


def _revisioned(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument(
        "--revision",
        type=positive_number,
        metavar="N",
        help="the version's revision you saw (default: read it from the market first)",
    )
    return parser


def _whats_new_options(parser: argparse.ArgumentParser) -> None:
    whats_new = parser.add_mutually_exclusive_group()
    whats_new.add_argument(
        "--whats-new",
        metavar="TEXT",
        help="what changed in this version, shown to users in the Store (Markdown)",
    )
    whats_new.add_argument(
        "--whats-new-file",
        type=Path,
        metavar="FILE",
        help="a UTF-8 file holding What's new",
    )


def _plugin_path(call: Call) -> str:
    return f"{PLUGINS}/{segment(call.arguments.plugin)}"


def _version_path(call: Call) -> str:
    return f"{_plugin_path(call)}/versions/{segment(call.arguments.version)}"


def _unsupported() -> MarketError:
    return MarketError(
        "this market keeps no versions: it is older than this tool; submit a build with "
        "`market dev builds submit`",
        code=VERSIONS_UNSUPPORTED,
    )


def _versions(call: Call) -> list[dict[str, Any]]:
    """The plugin's versions, as the market lists them."""
    plugin = call.get(_plugin_path(call))
    versions = plugin.get("versions") if isinstance(plugin, dict) else None
    if not isinstance(versions, list):
        raise _unsupported()
    return [version for version in versions if isinstance(version, dict)]


def _send(
    call: Call,
    method: str,
    path: str,
    body: Any = None,
    *,
    params: dict[str, str] | None = None,
) -> Any:
    """A write to a version route. A market without the route answers its router's `404
    not_found` or `405`: `versions_unsupported`, as the commands that read first say."""
    try:
        return call.send(method, path, body, params=params)
    except MarketError as error:
        if error.status == 405 or (error.status == 404 and error.code == "not_found"):
            raise _unsupported() from None
        raise


def _named_version(call: Call) -> dict[str, Any]:
    name = call.arguments.version
    for version in _versions(call):
        if version.get("name") == name:
            return version
    raise MarketError(
        f"{shown(call.arguments.plugin)} has no version {shown(name)}", code="version_not_found"
    )


def _revision(call: Call) -> int:
    given = getattr(call.arguments, "revision", None)
    if given is not None:
        return given
    revision = _named_version(call).get("revision")
    if not isinstance(revision, int) or isinstance(revision, bool):
        raise MarketError("the market's answer has no version revision", code="answer_invalid")
    return revision


def _whats_new(call: Call) -> str | None:
    text = call.arguments.whats_new
    if call.arguments.whats_new_file is not None:
        text = read_text_file(call.arguments.whats_new_file, "What's new")
    if text is not None and len(text) > MAX_CHANGELOG_LENGTH:
        raise UsageError(f"What's new is longer than {MAX_CHANGELOG_LENGTH} characters")
    return text


def list_versions(call: Call) -> Any:
    versions = _versions(call)
    return {"count": len(versions), "results": versions}


def show(call: Call) -> Any:
    version = _named_version(call)
    _note_page(call, version, submitted=False)
    return version


def create_version(call: Call) -> Any:
    body: dict[str, Any] = {"name": call.arguments.version}
    if call.arguments.build is not None:
        body["release_id"] = call.arguments.build
    whats_new = _whats_new(call)
    if whats_new is not None:
        body["whats_new"] = whats_new
    named = f"{call.arguments.plugin} {call.arguments.version}"
    try:
        answer = _send(call, "POST", f"{_plugin_path(call)}/versions", body)
    except MarketError as error:
        if error.code == "version_exists" and call.arguments.build is not None:
            command = f"market dev versions set {named} --build {call.arguments.build}"
            error.args = (f"{error}; it exists already: `{command}`",)
        explain_unreleased_version(error, call.arguments.plugin)
        raise
    if call.arguments.build is None:
        call.output.hint(
            market_command(call, f"market dev versions set {named} --build <release id>")
        )
    else:
        call.output.hint(market_command(call, f"market dev versions submit {named}"))
    return answer


def set_version(call: Call) -> Any:
    whats_new = _whats_new(call)
    if call.arguments.build is None and not call.arguments.no_build and whats_new is None:
        raise UsageError(
            "nothing to change: give --build, --no-build, --whats-new or --whats-new-file"
        )
    body: dict[str, Any] = {"revision": _revision(call)}
    if call.arguments.no_build:
        body["release_id"] = None
    elif call.arguments.build is not None:
        body["release_id"] = call.arguments.build
    if whats_new is not None:
        body["whats_new"] = whats_new
    return _send(call, "PUT", _version_path(call), body)


def rename_version(call: Call) -> Any:
    body = {"revision": _revision(call), "name": call.arguments.new_name}
    answer = _send(call, "POST", f"{_version_path(call)}/rename", body)
    if isinstance(answer, dict) and answer.get("build_cleared") is True:
        call.output.note(
            "note: its build was a build of another version, so it has none now: choose one "
            "with `market dev versions set --build`"
        )
    return answer


def delete(call: Call) -> Any:
    """Delete a draft version. With `--json` the data is the market's answer, as it was (`null`
    for its 204); a person reads a line saying what was deleted, then the next step."""
    answer = _send(call, "DELETE", _version_path(call), params={"revision": str(_revision(call))})
    plugin, version = call.arguments.plugin, call.arguments.version
    call.output.hint(market_command(call, f"market dev versions create {plugin} <version>"))
    if call.output.json_mode:
        return answer
    call.output.line(f"deleted version {shown(version)} of {shown(plugin)}; its builds stay")
    raise Done(answer, EXIT_OK, printed=True)


def submit(call: Call) -> Any:
    answer = _send(call, "POST", f"{_version_path(call)}/submit", {"revision": _revision(call)})
    if isinstance(answer, dict):
        _note_page(call, answer, submitted=True)
    return answer


def withdraw(call: Call) -> Any:
    return _send(call, "POST", f"{_version_path(call)}/withdraw", {"revision": _revision(call)})


def explain_unreleased_version(error: MarketError, plugin: str | None) -> None:
    """Say how to go on when the plugin has a version that is not released yet: the market allows
    one at a time. `plugin` None (the build shortcut knows only the build) shows `<plugin>` in the
    commands. The code and the market's details stay as they are."""
    if error.code != UNRELEASED_VERSION_EXISTS:
        return
    details = error.details if isinstance(error.details, dict) else {}
    version = details.get("version")
    subject = plugin or "the plugin"
    plugin = plugin or "<plugin>"
    if not isinstance(version, str) or not version:
        message = (
            f"{subject} has a version that is not released yet, and a plugin has one at a time: "
            f"find it with `market dev versions list {plugin}`"
        )
        error.args = (message,)
        return
    named = f"{plugin} {shown(version)}"
    message = (
        f"{subject} has version {shown(version)} not released yet, and a plugin has one at a "
        f"time: see it with `market dev versions show {named}`, then submit it (`market dev "
        f"versions submit {named}`) or delete it (`market dev versions delete {named}`)"
    )
    error.args = (message,)


def _note_page(call: Call, version: dict[str, Any], *, submitted: bool) -> None:
    """A note on the Store page change that goes, or went, to review with `version`. Nothing for
    a market that answers versions without `page` (older than pages going with versions)."""
    if "page" not in version:
        return
    page = version.get("page")
    if isinstance(page, dict):
        call.output.note(
            f"Store page: revision {shown(str(page.get('number')))} went to review with this version "
            f"({shown(page.get('state'))})"
        )
        return
    if submitted:
        call.output.note("Store page: no changes went to review with this version")
        return
    if version.get("state") not in EDITABLE_STATES:
        return
    listing = _readable_listing(call)
    if listing is None:
        return
    opened = listing.get("open")
    if not isinstance(opened, dict) or opened.get("state") == "in_review":
        call.output.note("Store page: no unsent changes go with this version")
        return
    call.output.note(
        f"Store page: its draft (revision {shown(str(opened.get('number')))}) goes to review with "
        "this version when you submit it"
    )


def _readable_listing(call: Call) -> dict[str, Any] | None:
    """The plugin's Store page, or None when it cannot be read (a token without `listing:read`):
    the note about it is then left out and the command goes on."""
    try:
        listing = call.get(f"{_plugin_path(call)}/listing")
    except MarketError:
        return None
    return listing if isinstance(listing, dict) else None
