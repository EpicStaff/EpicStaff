"""A plugin's Store page: its draft, media, listed switch and version deprecations, the same for a
developer's own plugin (`/developer/plugins/<id>`) and an administrator's market-owned plugin
(`/plugins/<id>`).

Every write names the listing's current `revision`, which the command reads first unless
`--revision` is given; a page changed meanwhile is 409 `revision_conflict`, exit 1.

The listed switch and deprecations are human-only for a developer: their personal sign-in does
them, and a token with `listing:request` makes a pending action for them to approve.

A developer's page is reviewed with the plugin's next version: they save the draft, and `market
dev versions submit` sends it to review with the version. Its standalone submit is the market's
409 `page_goes_with_version` (a market older than that still takes it); a market-owned plugin's
page is still submitted on its own (`market admin pages submit`).
"""

import argparse
import json
import mimetypes
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.market_service.call import Call, group, leaf, read_text_file
from epicstaff_plugin.cli.market_service.client import MarketError, segment
from epicstaff_plugin.cli.market_service.release_views import add_out_options
from epicstaff_plugin.cli.market_service.uploads import market_command
from epicstaff_plugin.cli.output import UsageError
from epicstaff_plugin.cli.prompts import FILE, prompted

MEDIA_KINDS = ("icon", "screenshot")
MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
MAX_DRAFT_BYTES = 256 * 1024
WHY_LISTED = "showing or hiding a plugin in the Store is a person's decision"
WHY_DEPRECATE = "deprecating a version is a person's decision"
DEVELOPER_BASE = "/developer/plugins"
PAGE_GOES_WITH_VERSION = "page_goes_with_version"


def register(
    listing: argparse._SubParsersAction,
    versions: argparse._SubParsersAction,
    base: str,
    *,
    human_only: bool,
    reads: bool,
) -> None:
    """Add the Store page commands to `listing` and the deprecations to `versions`.

    `base` is `/developer/plugins` or `/plugins`; `human_only`: the listed switch and the
    deprecations are human-only (a developer's); `reads`: add `show` and `history` too.
    """

    def plugin(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
        parser.add_argument("plugin", metavar="PLUGIN", help="the plugin id")
        parser.set_defaults(listing_base=base, listing_human_only=human_only)
        return parser

    def revisioned(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
        plugin(parser).add_argument(
            "--revision",
            type=int,
            metavar="N",
            help="the listing revision you saw (default: read it from the market first)",
        )
        return parser

    if reads:
        plugin(leaf(listing, "show", "show the Store page: published, draft, in review", show))
        plugin(leaf(listing, "history", "list the page's revisions", history, paged=True))
    draft = revisioned(leaf(listing, "draft", "save the page's draft from a JSON file", save_draft))
    prompted(
        draft.add_argument(
            "--file",
            type=Path,
            required=True,
            metavar="FILE",
            help="JSON file holding the draft's content, as `show` prints it under draft",
        ),
        "Draft file (JSON)",
        FILE,
    )
    revisioned(leaf(listing, "discard", "discard the page's draft", discard))
    developer = base == DEVELOPER_BASE
    revisioned(
        leaf(
            listing,
            "submit",
            "submit the draft for review on its own; a plugin you registered sends its page with "
            "`versions submit` instead"
            if developer
            else "submit the draft for review",
            submit,
        )
    )
    listed = revisioned(
        leaf(
            listing,
            "listed",
            "show the plugin in the Store, or hide it",
            set_listed,
            human_only=human_only,
        )
    )
    switch = listed.add_mutually_exclusive_group(required=True)
    switch.add_argument("--on", action="store_true", help="show it in the Store")
    switch.add_argument("--off", action="store_true", help="hide it from the Store")

    media = group(listing, "media", "the page's images", dest="media_command")
    add = plugin(leaf(media, "add", "upload an icon or a screenshot", add_media))
    prompted(
        add.add_argument("file", type=Path, metavar="FILE", help="PNG, JPEG, WebP or SVG image"),
        "Image file (PNG, JPEG, WebP or SVG)",
        FILE,
    )
    prompted(
        add.add_argument("--kind", choices=MEDIA_KINDS, required=True, help="what the image is"),
        "Image kind",
    )
    get = plugin(leaf(media, "get", "save an image of the page", get_media))
    get.add_argument("sha256", metavar="SHA256", help="the image's SHA-256, as `show` lists it")
    add_out_options(get, required=True)
    delete = plugin(leaf(media, "delete", "delete an image of the page", delete_media))
    delete.add_argument("sha256", metavar="SHA256", help="the image's SHA-256")

    deprecate = revisioned(
        leaf(
            versions,
            "deprecate",
            "deprecate a published version, with a message for its users",
            deprecate_version,
            human_only=human_only,
        )
    )
    deprecate.add_argument("version", metavar="VERSION", help="the version")
    deprecate.add_argument("--message", required=True, help="why, shown in the Store")
    undeprecate = revisioned(
        leaf(
            versions,
            "undeprecate",
            "withdraw a version's deprecation",
            undeprecate_version,
            human_only=human_only,
        )
    )
    undeprecate.add_argument("version", metavar="VERSION", help="the version")


def _base(call: Call) -> str:
    return f"{call.arguments.listing_base}/{segment(call.arguments.plugin)}"


def _revision(call: Call) -> int:
    given = getattr(call.arguments, "revision", None)
    if given is not None:
        return given
    overview = call.get(f"{_base(call)}/listing")
    revision = overview.get("revision") if isinstance(overview, dict) else None
    if not isinstance(revision, int) or isinstance(revision, bool):
        raise MarketError("the market's answer has no listing revision", code="answer_invalid")
    return revision


def _write(call: Call, method: str, path: str, body: dict[str, Any], why: str) -> Any:
    if call.arguments.listing_human_only:
        return call.decide(method, path, body, confirm=False, why=why)
    return call.send(method, path, body)


def show(call: Call) -> Any:
    return call.get(f"{_base(call)}/listing")


def history(call: Call) -> Any:
    return call.list(f"{_base(call)}/listing/history")


def _developer(call: Call) -> bool:
    return call.arguments.listing_base == DEVELOPER_BASE


def save_draft(call: Call) -> Any:
    text = read_text_file(call.arguments.file, "the draft", limit=MAX_DRAFT_BYTES)
    try:
        content = json.loads(text)
    except json.JSONDecodeError as error:
        raise UsageError(f"the draft {call.arguments.file} is not JSON: {error}") from None
    answer = call.send(
        "PUT", f"{_base(call)}/listing/draft", {"revision": _revision(call), "content": content}
    )
    if _developer(call):
        call.output.hint(
            market_command(call, f"market dev versions submit {call.arguments.plugin} <version>")
        )
    return answer


def discard(call: Call) -> Any:
    return call.send("DELETE", f"{_base(call)}/listing/draft", {"revision": _revision(call)})


def submit(call: Call) -> Any:
    try:
        return call.send(
            "POST", f"{_base(call)}/listing/draft/submit", {"revision": _revision(call)}
        )
    except MarketError as error:
        if error.code == PAGE_GOES_WITH_VERSION and _developer(call):
            plugin = call.arguments.plugin
            message = (
                f"{plugin}'s Store page is reviewed with its next version, not on its own: keep "
                f"the draft (`market dev listing draft {plugin} --file <file>`) and submit a "
                f"version, which sends it too: `market dev versions submit {plugin} <version>`"
            )
            error.args = (message,)
        raise


def set_listed(call: Call) -> Any:
    body = {"revision": _revision(call), "listed": call.arguments.on}
    return _write(call, "PUT", f"{_base(call)}/listing/listed", body, WHY_LISTED)


def deprecate_version(call: Call) -> Any:
    body = {"revision": _revision(call), "message": call.arguments.message}
    return _write(call, "PUT", _version_path(call), body, WHY_DEPRECATE)


def undeprecate_version(call: Call) -> Any:
    return _write(call, "DELETE", _version_path(call), {"revision": _revision(call)}, WHY_DEPRECATE)


def _version_path(call: Call) -> str:
    return f"{_base(call)}/versions/{segment(call.arguments.version)}/deprecation"


def add_media(call: Call) -> Any:
    path: Path = call.arguments.file
    media_type = MEDIA_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
    if media_type not in MEDIA_TYPES.values():
        raise UsageError(f"{path} is not a PNG, JPEG, WebP or SVG image (by its extension)")
    try:
        with path.open("rb") as file:
            return call.client.upload_raw(
                f"{_base(call)}/media", file, media_type, {"kind": call.arguments.kind}
            ).data
    except OSError as error:
        raise UsageError(f"cannot read {path}: {error.strerror}") from None


def get_media(call: Call) -> Any:
    out: Path = call.arguments.out
    size = call.client.download(
        f"{_base(call)}/media/{segment(call.arguments.sha256)}", out, force=call.arguments.force
    )
    call.output.note(f"wrote {out} ({size} bytes)")
    return {"out": str(out), "bytes": size}


def delete_media(call: Call) -> Any:
    return call.send("DELETE", f"{_base(call)}/media/{segment(call.arguments.sha256)}")
