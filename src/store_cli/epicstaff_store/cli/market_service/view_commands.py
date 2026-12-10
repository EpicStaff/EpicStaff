"""`market view`: one screen of the market in one read (`views`).

GET /api/cli/views/account               profile, two_factor, sessions, pending_actions, tokens
GET /api/cli/views/keys                  keys
GET /api/cli/views/plugins               plugins, plugin_ids
GET /api/cli/views/plugins/{plugin}      plugin, builds, listing
GET /api/cli/views/review                releases (awaiting review), page_reviews
GET /api/cli/views/review/{release}      release

From a market older than views the same document is composed from those parts' own endpoints.
"""

import argparse
import re
from typing import Any

from epicstaff_store.cli.market_service.call import Call, leaf
from epicstaff_store.cli.output import UsageError

NAMES = ("account", "keys", "plugins", "review")
WITH_SUBJECT = frozenset({"plugins", "review"})
SUBJECT = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


def register(market_commands: argparse._SubParsersAction) -> None:
    command = leaf(
        market_commands,
        "view",
        "read one screen of the market at once: your account, keys, plugins or one plugin, or "
        "(administrators) the review queue or one release",
        view,
        data=("view", "generated_at", "one key per part, each the part's own endpoint's answer"),
    )
    command.add_argument("name", choices=NAMES, metavar="NAME", help=" | ".join(NAMES))
    command.add_argument(
        "subject",
        nargs="?",
        metavar="ID",
        help="with plugins: one plugin's id; with review: one release's id",
    )


def view(call: Call) -> Any:
    return call.view(view_path(call.arguments.name, call.arguments.subject))


def view_path(name: str, subject: str | None) -> str:
    """The view's path below `/api/cli`.

    Raises:
        UsageError: An id given where none is taken, or one no view can name.
    """
    if subject is None:
        return f"/views/{name}"
    if name not in WITH_SUBJECT:
        raise UsageError(f"`market view {name}` takes no id")
    if not SUBJECT.match(subject) or set(subject) == {"."}:
        raise UsageError(f"{subject!r} is not a plugin or release id")
    return f"/views/{name}/{subject}"
