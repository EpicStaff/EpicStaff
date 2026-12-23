"""The work panes of the main screen, one per menu item: Folder, Plugins, Keys, Account, Review.

Each lists things and acts on the selected one with single keys; it runs commands through the
main screen (`MainScreen.run`), which runs them in a worker thread, shows progress in the header
and the log strip, and asks the person in popups. A view's keys are bindings whose
`check_action` says where they work, so the key bar lists only the keys that work now.

A market screen (a view, or a plugin's or a release's details) is drawn from one view of the
market (`MainScreen.view`): every tab of it from the same copy. Its writes ask the market to
answer with that view (`MainScreen.run(view=...)`) and draw it again from the answer. A build's
or a release's heavy tabs (findings, permissions, diff, files, log) are read when shown, and kept
as long (`MainScreen.read`).

Every value from the market, a file or a package passes `presenting.text` and reaches a widget
through `plain` (`widgets`).
"""

import difflib
import json
import os
import shlex
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widget import Widget
from textual.widgets import OptionList

from epicstaff_store.cli.human import shown_text
from epicstaff_store.cli.invoke import CommandResult
from epicstaff_store.cli.keys import read_secret_key
from epicstaff_store.cli.market_service import views as market_views
from epicstaff_store.cli.market_service.columns import moment_text
from epicstaff_store.cli.market_service.profiles import expired
from epicstaff_store.cli.output import UsageError
from epicstaff_store.cli.prompts import complete_path
from epicstaff_store.tui import detect, engine, presenting
from epicstaff_store.tui.engine import BUILD_CHECK, lookup, still_checked
from epicstaff_store.tui.popup import Ask, Choice, Pick, PickMany, Step, choices
from epicstaff_store.tui.session import find_sample, new_plugin
from epicstaff_store.tui.widgets import (
    BODY,
    BUSY,
    CRUMB,
    DIM,
    FAILED,
    GREEN,
    NONE,
    OK,
    ORANGE,
    RED,
    Row,
    Table,
    Tabs,
    TextPane,
    mark,
    plain,
)

if TYPE_CHECKING:
    from epicstaff_store.tui.main import MainScreen


def paths(text: str) -> list[str]:
    """Tab completion of a path in a popup."""
    found, index = [], 0
    while (match := complete_path(text, index)) is not None and index < 200:
        found.append(match)
        index += 1
    return found


def _expanded(path: str) -> Path:
    return Path(os.path.expanduser(path.strip()))


@dataclass(frozen=True)
class _Edit:
    """One text edited in $EDITOR and sent in one request (`PluginsView._edit_and_save`)."""

    suffix: str
    prefix: str
    instead: str
    problem: Callable[[str], str | None]
    """Why the edited text is not sent (not JSON, unchanged); None to send it."""
    command: Callable[[str], list[str]]
    """The command that sends the file it is written to."""
    busy: str
    then: Callable[[CommandResult], None]
    again: Callable[[str], None]
    """Edit again, starting from the kept file."""


def results(data: Any) -> list[dict[str, Any]]:
    """The rows of a list answer: `results`, or the answer itself when it is a list."""
    rows = data.get("results") if isinstance(data, dict) else data
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def cell(value: Any) -> str:
    return presenting.text(value)


def when(value: Any) -> str:
    return moment_text(value, datetime.now().astimezone())


def state_mark(state: Any) -> str:
    if state in BUILD_CHECK.waiting:
        return BUSY
    if state in BUILD_CHECK.refused or state in ("revoked", "withdrawn", "cannot_be_published"):
        return FAILED
    if state in ("ready", "in_review", "submitted", "approved", "published", "released", "active"):
        return OK
    return NONE


EDITABLE_VERSION_STATES = frozenset({"draft", "rejected"})
"""A version whose build, What's new and name may change: a draft, or a rejected one (a draft
again). In review, approved, released, revoked and `cannot_be_published` versions are locked, and
so is a state this tool does not know."""
SETTLED_VERSION_STATES = frozenset({"released", "revoked", "cannot_be_published"})
"""The states of a version that is not the plugin's unreleased one: a plugin has at most one
version in any other state (draft, in review, approved, rejected, or one this tool does not
know), and a new version is offered only when it has none, as the market allows."""
ATTENTION_RED = frozenset(
    {"blocked", "build_failed", "version_rejected", "version_cannot_be_published"}
)
"""The kinds of a plugin's `attention` that say something went wrong; the others are news."""
NO_BUILD = "no build"
CHANGED_MEANWHILE = frozenset({"revision_conflict", "version_locked"})
"""Refusals of a version change because the version changed since it was shown."""


def version_allows(version: dict[str, Any], action: str) -> bool:
    """Whether the market lets the person do `action` to `version` now, as its `can` says
    (submit, rename, delete, withdraw, deprecate, undeprecate). `edit`, choosing the build or
    editing What's new, which `can` does not name, follows the state. A version from an older
    market's Store page has no `can`: only its deprecation changes."""
    can = version.get("can")
    if action == "edit":
        return isinstance(can, dict) and version.get("state") in EDITABLE_VERSION_STATES
    if isinstance(can, dict):
        return can.get(action) is True
    deprecated = bool(version.get("deprecated"))
    return {"deprecate": not deprecated, "undeprecate": deprecated}.get(action, False)


def unreleased_version(versions: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The plugin's one version that is not released yet, if any."""
    return next(
        (version for version in versions if version.get("state") not in SETTLED_VERSION_STATES),
        None,
    )


UNSENT_PAGE_STATES = frozenset({"draft", "rejected"})
"""The states of a Store page's open revision that are not in review: a version's submit sends
it with the version (on a market older than that, `listing submit` sends it on its own)."""


def unsent_page(listing: dict[str, Any] | None) -> dict[str, Any] | None:
    """The Store page's open revision that is not in review, if there is one."""
    opened = listing.get("open") if isinstance(listing, dict) else None
    if isinstance(opened, dict) and opened.get("state") in UNSENT_PAGE_STATES:
        return opened
    return None


def store_page_going(listing: dict[str, Any] | None) -> str:
    """What a version's submit sends of the Store page, read from the page: its unsent draft, or
    nothing. None read (a token without `listing:read`): it is not known."""
    if listing is None:
        return "Its Store page draft, if there is one, goes to review with it."
    unsent = unsent_page(listing)
    if unsent is None:
        return "No Store page changes go with it."
    return f"The Store page draft #{cell(unsent.get('number'))} goes to review with it."


def version_core(version: Any) -> str:
    """A build's version without its `+build` part: the version it is a build of."""
    return cell(version).split("+", 1)[0]


def build_label(build: dict[str, Any]) -> str:
    """A build as a person picks it: `2.1.0 (3)`, or its release id from a market without
    numbers."""
    number = build.get("number")
    if isinstance(number, int) and not isinstance(number, bool):
        return f"{cell(build.get('version'))} ({number})"
    return cell(build.get("release_id"))


def build_choices(
    builds: Sequence[dict[str, Any]], version: str | None
) -> dict[str, dict[str, Any]]:
    """The ready builds a version may choose, by `build_label`: not chosen by another version,
    and, for a named `version`, builds of it."""
    found = {}
    for build in builds:
        used_by = lookup(build, "used_by.version")
        if build.get("state") != "ready" or (used_by and used_by != version):
            continue
        if version is not None and version_core(build.get("version")) != version:
            continue
        found[build_label(build)] = build
    return found


def part_lines(view: dict[str, Any], part: str) -> Text:
    """A part of a view to read as it is; a part the credential may not read is said so."""
    if part not in view:
        return plain("not readable with this credential", style=DIM)
    return result_lines(CommandResult((), 0, data=view[part]))


def result_lines(result: CommandResult) -> Text:
    """A command's result to read: why it failed, or its data; a list as aligned columns."""
    if not result.ok:
        return plain(presenting.failure_lines(result), style=RED)
    lines = []
    pending = presenting.pending_action_line(result.data)
    if pending:
        lines.append(pending)
    lines += presenting.warning_lines(result.data)
    rows = results(result.data)
    if rows:
        headers, cells = presenting.table(rows)
        widths = [
            min(max([len(header)] + [len(row[index]) for row in cells]), 40)
            for index, header in enumerate(headers)
        ]
        lines.append(
            "  ".join(header.ljust(width) for header, width in zip(headers, widths, strict=False))
        )
        for row in cells:
            lines.append(
                "  ".join(value.ljust(width) for value, width in zip(row, widths, strict=False))
            )
    else:
        lines += presenting.data_lines(result.data)
    return plain(lines, style=BODY)


class View(Vertical):
    """One menu item's work pane."""

    NAME = ""
    DEFAULT_CSS = "View { height: 1fr; }"

    def __init__(self, main: "MainScreen"):
        super().__init__()
        self.main = main
        self.loaded = False
        """Read once for this account: while a command runs, showing it again keeps what it
        shows instead of saying it is not loaded."""
        self._loads_itself = False

    @property
    def session(self):
        return self.main.session

    def title(self) -> str:
        return self.NAME

    def focus_target(self) -> Widget:
        return self.query(Table).first().rows

    def filter_target(self) -> Table | None:
        focused = self.app.focused
        for table in self.query(Table):
            if table.display and focused is table.rows:
                return table
        return None

    def enter_hint(self) -> str | None:
        """What enter does in this view now, for the key bar."""
        return None

    def has_tabs(self) -> bool:
        """Whether `[` and `]` turn tabs here now (`action_tab`), from the work pane or the
        menu."""
        return False

    def shown(self) -> None:
        """The view is now the work pane's: draw what it shows, from the kept copy of the
        market's view while fresh, else read again (`MainScreen.view`)."""
        if self._loads_itself:
            self._loads_itself = False
            return
        if self.loaded and self.main.busy is not None:
            return  # a command runs: what the view shows stays until it is shown again
        self.loaded = True
        self.reload()

    def loads_itself(self) -> None:
        """The caller reads what the view shows right after showing it (an upload opens its
        build): the next `shown` reads nothing."""
        self.loaded = True
        self._loads_itself = True

    def reload(self, fresh: bool = False) -> None:
        """Draw what the view shows, reading what is not kept; `fresh`: read it whatever is
        kept (ctrl+r)."""

    def back(self) -> bool:
        """esc: up one level; False at the top."""
        return False

    def account_changed(self) -> None:
        """Signed in or out: what the view showed belongs to another account."""
        self.loaded = False

    def hidden(self) -> None:
        """The view left the work pane (another menu item, help, a command's output)."""

    def not_loaded(self, pane: TextPane) -> None:
        """A load the main screen refused because another command runs."""
        pane.show("not loaded: another command is running; ctrl+r loads it", style=DIM)

    def binding_description(self, action: str) -> str | None:
        """A key bar description that changes with the view (a count); None: the binding's."""
        return None

    def refresh_bindings_soon(self) -> None:
        self.main.retitle()
        self.screen.refresh_bindings()


class MarketView(View):
    """A view of the market: says how to sign in while nobody is."""

    def signed_in(self) -> bool:
        return self.session.account is not None

    def not_signed_in(self, table: Table) -> None:
        table.set_rows([])
        table.set_empty("not signed in — press S to sign in")


class RevokedRows:
    """A list's revoked (or expired) rows stay out of sight until the person asks for them.

    The view keeps every row here; the table gets the ones in sight. Showing them is turned off
    again when the person leaves the list.
    """

    def __init__(self, table: Table, is_hidden_row: Callable[[dict[str, Any]], bool], label: str):
        self.table = table
        self.is_hidden_row = is_hidden_row
        self.label = label
        self.showing = False
        self._rows: list[Row] = []

    @property
    def hidden_count(self) -> int:
        return 0 if self.showing else sum(1 for row in self._rows if self.is_hidden_row(row.data))

    def set_rows(self, rows: Sequence[Row]) -> None:
        self._rows = list(rows)
        self._draw()

    def toggle(self) -> None:
        self.showing = not self.showing
        self._draw()

    def reset(self, *, draw: bool = True) -> None:
        """Back to hiding them: the person left the list. `draw=False`: the table now shows
        another list, and these rows are forgotten."""
        if not draw:
            self._rows = []
        if self.showing:
            self.showing = False
            if draw:
                self._draw()

    def drop(self, key: str) -> None:
        """A row revoked here leaves the list at once, before the list is read again."""
        self._rows = [row for row in self._rows if row.key != key]
        self._draw()

    def description(self) -> str:
        return f"hide {self.label}" if self.showing else f"{self.hidden_count} {self.label} hidden"

    def _draw(self) -> None:
        self.table.set_rows(
            self._rows
            if self.showing
            else [row for row in self._rows if not self.is_hidden_row(row.data)]
        )


SCOPE_LEVELS = {
    "read": "reads only",
    "write": "reads and changes",
    "request": "asks: you approve each decision (Pending)",
}


def scope_help(scope: str) -> str:
    """A token scope `area:level` in words, for the scopes popup."""
    return SCOPE_LEVELS.get(scope.partition(":")[2], "")


def revoked_key(key: dict[str, Any]) -> bool:
    return key.get("state") == "revoked" or bool(key.get("revoked"))


def revoked_or_expired_token(token: dict[str, Any]) -> bool:
    """A developer token says its `state`; an administrator's only `revoked` and `expires_at`."""
    return (
        bool(token.get("revoked"))
        or token.get("state") in ("revoked", "expired")
        or expired(token.get("expires_at"))
    )


# --- Folder ---------------------------------------------------------------------------------------

REMEMBERED_PATHS = (
    ("spa_dir", "the built app"),
    ("spa_lock", "the app's lock"),
    ("sdk_wheel", "the SDK wheel"),
    ("key", "the signing key"),
    ("package_built", "the last package"),
)
"""The paths a folder remembers, as `c` offers to forget them."""


class FolderView(View):
    NAME = "Folder"
    DEFAULT_CSS = """
    FolderView > Table { height: auto; max-height: 12; }
    FolderView > Table > RowList { height: auto; max-height: 11; }
    FolderView > TextPane { height: 1fr; margin-top: 1; }
    """
    BINDINGS = [
        Binding("v", "validate", "validate"),
        Binding("p", "pack", "pack"),
        Binding("u", "upload", "upload"),
        Binding("o", "open", "open path"),
        Binding("n", "new", "new plugin"),
        Binding("a", "app", "app folder"),
        Binding("w", "wheel", "SDK wheel"),
        Binding("c", "forget_path", "forget a path"),
        Binding("x", "forget_folder", "forget folder"),
        Binding("r", "reload", "refresh"),
    ]

    def compose(self) -> ComposeResult:
        yield Table(
            ["ID", "VERSION", "PATH"], empty="no plugin folder yet: o opens one, n makes one"
        )
        yield TextPane(id="folder-details", can_focus=False)

    def enter_hint(self) -> str | None:
        return "switch folder"

    def reload(self, fresh: bool = False) -> None:
        table = self.query_one(Table)
        current = self.session.folder
        folders = self.session.folders()
        if current is not None and current not in folders:
            folders.insert(0, current)
        table.set_rows(
            [
                Row(
                    str(folder.path),
                    (cell(folder.plugin_id), cell(folder.version), cell(folder.path)),
                    mark=OK if folder == current else NONE,
                    data=folder,
                )
                for folder in folders
            ],
            select=str(current.path) if current is not None else None,
        )
        self._details()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self._details()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        row = self.query_one(Table).current
        if row is not None:
            self.session.open_folder(row.key)
            self.main.say(f"working on {cell(row.data.plugin_id)} {cell(row.data.version)}")
            self.main.folder_changed()

    def _selected(self) -> detect.PluginFolder | None:
        row = self.query_one(Table).current
        return row.data if row is not None else None

    def _details(self) -> None:
        folder = self._selected()
        pane = self.query_one("#folder-details", TextPane)
        if folder is None:
            pane.show("")
            return
        values = self.session.values(folder)
        text = Text()

        def line(name: str, kind: str | None, value: str) -> None:
            text.append(f"{name:<10}", style=DIM)
            if kind is not None:
                text.append_text(mark(kind))
                text.append(" ")
            text.append(value + "\n", style=BODY)

        line("id", None, cell(folder.plugin_id))
        line("version", None, cell(folder.version))
        line("path", None, cell(folder.path))
        app = self._app(folder, values)
        if not folder.has_spa:
            line("app", None, "no single-page app")
        elif app is not None:
            line("app", OK, f"{cell(app.path)} ({app.origin})")
        else:
            line("app", FAILED, "not built in spa/dist: a chooses the built app")
        if folder.has_spa:
            lock = self._lock(folder, values, app)
            line(
                "app lock",
                OK if lock else NONE,
                f"{cell(lock.path)} ({lock.origin})"
                if lock
                else "none found: pack goes without one, which a market blocks; a chooses it",
            )
        if not detect.needs_sdk_wheel(folder):
            line(
                "SDK wheel",
                OK if folder.has_backend else None,
                "pinned in the lock" if folder.has_backend else "no backend",
            )
        else:
            wheel = self._wheel(folder, values)
            line(
                "SDK wheel",
                OK if wheel else FAILED,
                f"{cell(wheel.path)} ({wheel.origin})" if wheel else "none in dist/: w chooses it",
            )
        key = values.get("key")
        line("key", OK if key else NONE, cell(key) if key else "none remembered: p asks for it")
        validated = values.get("validated")
        line(
            "validate",
            {"passed": OK, "failed": FAILED}.get(validated or "", NONE),
            validated or "not run here",
        )
        package = values.get("package_built")
        line(
            "package",
            OK if package else NONE,
            f"{cell(package)} (verified)" if package else "none: p packs",
        )
        build = values.get("uploaded_release")
        if build:
            state = values.get("uploaded_release_state")
            line(
                "build",
                state_mark(state),
                f"{cell(values.get('uploaded_version'))} {cell(state)} ({cell(build)})",
            )
        pane.show(text)

    # --- actions -------------------------------------------------------------------------------

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if not self.is_mounted:
            return True
        if action in ("validate", "pack"):
            return self.session.folder is not None
        if action == "app":
            return self.session.folder is not None and self.session.folder.has_spa
        if action == "wheel":
            return self.session.folder is not None and self.session.folder.has_backend
        if action == "upload":
            return self._package() is not None
        if action == "forget_folder":
            return self._selected() is not None
        if action == "forget_path":
            selected = self._selected()
            return selected is not None and bool(self._remembered_paths(selected))
        return True

    def _package(self) -> str | None:
        package = self.session.values().get("package_built")
        return package if package and Path(package).is_file() else None

    def action_reload(self) -> None:
        # Nothing here is read from a market: never held back by ctrl+r's wait.
        self.reload()

    # --- forgetting what is remembered ------------------------------------------------------------

    def _remembered_paths(self, folder: detect.PluginFolder) -> list[tuple[str, str, str]]:
        """(name, what it is, path) of each path remembered for `folder`."""
        values = self.session.values(folder)
        return [(name, what, values[name]) for name, what in REMEMBERED_PATHS if values.get(name)]

    def action_forget_folder(self) -> None:
        folder = self._selected()
        if folder is None:
            return

        def forget() -> None:
            self.session.forget_folder(folder)
            self.main.say(f"✓ forgot {cell(folder.path)}; nothing on disk changed", GREEN)
            self.main.folder_changed()

        self.main.confirm(
            "Forget a plugin folder",
            f"Forget {cell(folder.plugin_id)} at {cell(folder.path)}?",
            forget,
            consequence="It leaves this list with everything remembered for it (app, lock, "
            "wheel, key, package, build). Only the memory changes: the folder and its files stay. "
            "o opens it again.",
            runs=False,
        )

    def action_forget_path(self) -> None:
        folder = self._selected()
        if folder is None:
            return
        remembered = {what: (name, path) for name, what, path in self._remembered_paths(folder)}
        if not remembered:
            self.main.say("nothing remembered for this folder")
            return

        def forget(what: str) -> None:
            name, path = remembered[what]

            def forgotten() -> None:
                self.session.forget(folder, name)
                self.main.say(f"✓ forgot {what}; {cell(path)} stays on disk", GREEN)
                self.reload()
                self.refresh_bindings_soon()

            self.main.confirm(
                "Forget a remembered path",
                f"Forget {what} {cell(path)} for {cell(folder.plugin_id)}?",
                forgotten,
                consequence="Only the memory changes: the file stays. The next command finds "
                "it again or asks."
                + (" The key is no longer offered in any folder." if name == "key" else ""),
                runs=False,
            )

        self.main.popup(
            f"Forget a path of {folder.plugin_id}",
            [
                Pick(
                    "what",
                    "Which remembered path to forget:",
                    [Choice(what, cell(path)) for what, (_name, path) in remembered.items()],
                )
            ],
            lambda values: forget(values["what"]),
            runs=False,
        )

    def action_open(self) -> None:
        self.main.ask(
            "Open a plugin folder",
            "The folder that holds manifest.json:",
            self._open,
            value=str(self.session.current) + os.sep,
            complete=paths,
            runs=False,
        )

    def _open(self, path: str) -> None:
        folder = self.session.open_folder(path.strip())
        if folder is None:
            self.main.say(f"{cell(path)} holds no manifest.json", RED)
            return
        self.main.say(f"working on {cell(folder.plugin_id)} {cell(folder.version)}")
        self.main.folder_changed()

    def action_new(self) -> None:
        found = find_sample(self.session.current, Path(__file__).parent)
        steps: list[Step] = []
        if found is None:
            steps.append(
                Ask("sample", "Copy the weather sample plugin from the folder:", complete=paths)
            )
        steps += [
            Ask(
                "folder",
                "Make the new plugin in the folder:",
                value=str(Path.cwd() / "my-plugin"),
                complete=paths,
            ),
            Ask(
                "plugin_id",
                "Plugin id (lowercase letters, digits and dashes):",
                value=lambda values: _expanded(values["folder"]).name,
            ),
        ]

        def create(values: dict[str, Any]) -> None:
            sample = found or _expanded(values["sample"])
            if not (sample / detect.MANIFEST).is_file():
                self.main.say(f"{cell(sample)} holds no manifest.json", RED)
                return
            self._create(sample, _expanded(values["folder"]), values["plugin_id"].strip())

        self.main.popup("New plugin", steps, create, runs=False)

    def _create(self, sample: Path, target: Path, plugin_id: str) -> None:
        try:
            folder = new_plugin(sample, target, plugin_id)
        except (OSError, ValueError) as error:
            self.main.say(cell(error), RED)
            return
        self.session.open_folder(str(folder.path))
        self.main.say(f"made {cell(folder.path)} from the sample: rename what still says weather")
        self.main.folder_changed()

    # --- the built app, its lock and the SDK wheel ---------------------------------------------

    def _app(self, folder: detect.PluginFolder, values: dict[str, str]) -> detect.InUse | None:
        return detect.app_in_use(folder, values.get("spa_dir"))

    def _lock(
        self, folder: detect.PluginFolder, values: dict[str, str], app: detect.InUse | None
    ) -> detect.InUse | None:
        return detect.lock_in_use(folder, app.path if app else None, values.get("spa_lock"))

    def _wheel(self, folder: detect.PluginFolder, values: dict[str, str]) -> detect.InUse | None:
        return detect.wheel_in_use(folder, self.session.current, values.get("sdk_wheel"))

    def _app_step(self, folder: detect.PluginFolder) -> Ask:
        app = self._app(folder, self.session.values())
        return Ask(
            "spa_dir",
            "The built app: the folder its build writes, holding index.html:",
            value=str(app.path) if app else str(folder.path) + os.sep,
            complete=paths,
            check=detect.app_problem,
        )

    def _lock_step(self, folder: detect.PluginFolder) -> Ask:
        values = self.session.values()

        def guess(answers: dict[str, Any]) -> str:
            answered = answers.get("spa_dir")
            if isinstance(answered, str) and answered.strip():
                app: Path | None = _expanded(answered)
            else:
                in_use = self._app(folder, values)
                app = in_use.path if in_use else None
            lock = detect.lock_in_use(folder, app, values.get("spa_lock"))
            if lock is not None:
                return str(lock.path)
            near = detect.lock_near(app) if app is not None else None
            return str(near) if near else ""

        return Ask(
            "spa_lock",
            "The app's package-lock.json; leave empty to pack without a lock (a market blocks "
            "an app without one):",
            value=guess,
            complete=paths,
            check=detect.lock_problem,
            optional=True,
        )

    def _wheel_step(self, folder: detect.PluginFolder) -> Ask:
        wheel = self._wheel(folder, self.session.values())
        return Ask(
            "sdk_wheel",
            "The SDK wheel to add (epicstaff_plugin-<version>-py3-none-any.whl):",
            value=str(wheel.path) if wheel else str(folder.path) + os.sep,
            complete=paths,
            check=detect.wheel_problem,
        )

    def _missing(self, folder: detect.PluginFolder, *, packing: bool) -> list[Step]:
        """The questions for what a command needs and is not known, so it is never run knowing
        it fails for want of them; and, for a pack, the app's lock, which it may go without (a
        warning; a market blocks the app)."""
        values = self.session.values()
        app = self._app(folder, values)
        steps: list[Step] = []
        if folder.has_spa and app is None:
            steps.append(self._app_step(folder))
        if packing and folder.has_spa and (app is None or self._lock(folder, values, app) is None):
            steps.append(self._lock_step(folder))
        if packing and detect.needs_sdk_wheel(folder) and self._wheel(folder, values) is None:
            steps.append(self._wheel_step(folder))
        return steps

    def _remember_paths(self, answers: dict[str, Any]) -> None:
        chosen = {
            name: str(_expanded(answers[name]).resolve())
            for name in ("spa_dir", "spa_lock", "sdk_wheel")
            if isinstance(answers.get(name), str) and answers[name].strip()
        }
        if chosen:
            self.session.remember(chosen)

    def action_app(self) -> None:
        folder = self.session.folder
        assert folder is not None

        def chosen(answers: dict[str, Any]) -> None:
            self._remember_paths(answers)
            self.main.say(
                f"✓ the app of {cell(folder.plugin_id)} and its lock are remembered", GREEN
            )
            self.reload()

        self.main.popup(
            f"App of {folder.plugin_id}",
            [self._app_step(folder), self._lock_step(folder)],
            chosen,
            runs=False,
        )

    def action_wheel(self) -> None:
        folder = self.session.folder
        assert folder is not None

        def chosen(answers: dict[str, Any]) -> None:
            self._remember_paths(answers)
            self.main.say(f"✓ the SDK wheel of {cell(folder.plugin_id)} is remembered", GREEN)
            self.reload()

        self.main.popup(
            f"SDK wheel of {folder.plugin_id}", [self._wheel_step(folder)], chosen, runs=False
        )

    def _show_problems(self, title: str, result: CommandResult) -> None:
        """Every problem a failed validate or pack found, in the work pane: the key bar holds
        only the first line."""
        lines = presenting.failure_lines(result)
        if len(lines) > 1:
            self.main.show_output(title, lines)

    def _show_warnings(self, title: str, *results: CommandResult | None) -> list[str]:
        warnings = [
            line
            for result in results
            if result is not None
            for line in presenting.warning_lines(result.data)
        ]
        for warning in warnings:
            self.main.log_line(f"  {warning}")
        if warnings:
            self.main.show_output(title, warnings)
        return warnings

    # --- validate, pack, upload -----------------------------------------------------------------

    def action_validate(self) -> None:
        folder = self.session.folder
        assert folder is not None
        missing = self._missing(folder, packing=False)
        if missing:

            def answered(answers: dict[str, Any]) -> None:
                self._remember_paths(answers)
                self._validate(folder)

            self.main.popup("Validate", missing, answered)
            return
        self._validate(folder)

    def _validate(self, folder: detect.PluginFolder) -> None:
        command = ["validate", str(folder.path)]
        app = self._app(folder, self.session.values())
        if app is not None:
            command += ["--spa-dir", str(app.path)]

        def done(result: CommandResult) -> None:
            self.session.remember({"validated": "passed" if result.ok else "failed"})
            if result.ok:
                warned = self._show_warnings(f"validate {folder.plugin_id}: warnings", result)
                self.main.say(
                    f"✓ {cell(folder.plugin_id)} {cell(folder.version)} is valid"
                    + (f", with {len(warned)} warning(s)" if warned else ""),
                    ORANGE if warned else GREEN,
                )
            else:
                self.main.failed(result)
                self._show_problems(f"validate {folder.plugin_id}: failed", result)
            self.reload()

        self.main.run(command, busy="validating", done=done)

    def action_pack(self) -> None:
        folder = self.session.folder
        assert folder is not None
        keys = self.session.key_files()
        remembered = self.session.values().get("key") or (keys[0] if keys else None)
        key_step = Ask(
            "key",
            "The secret key to sign the package with (.key):",
            value=remembered or self.session.key_prefix() + ".key",
            complete=paths,
        )

        def answered(answers: dict[str, Any]) -> None:
            self._remember_paths(answers)
            self._pack(os.path.expanduser(answers["key"].strip()))

        self.main.popup(
            "Pack and verify", [*self._missing(folder, packing=True), key_step], answered
        )

    def _pack(self, key: str) -> None:
        folder = self.session.folder
        assert folder is not None
        values = self.session.values()
        command = [
            "pack",
            str(folder.path),
            "--key",
            key,
            "--out",
            str(detect.package_path(folder)),
        ]
        app = self._app(folder, values)
        if app is not None:
            command += ["--spa-dir", str(app.path)]
        lock = self._lock(folder, values, app)
        if lock is not None:
            command += ["--spa-lock", str(lock.path)]
        if detect.downloads_wheels(folder):
            command.append("--download-wheels")
        wheel = self._wheel(folder, values)
        if wheel is not None:
            command += ["--local-wheel", str(wheel.path)]
        self.main.log_line(f"$ epicstaff-store {shlex.join(command)}")

        def work(person, listener) -> engine.Packed:
            return engine.pack_and_verify(
                self.session.runner, command, person=person, listener=listener
            )

        def done(packed: engine.Packed) -> None:
            if packed.ok:
                self.session.remember({"package_built": packed.path, "key": key})
                self.session.state.remember_key_file(key)
                warned = self._show_warnings(
                    f"pack {folder.plugin_id}: warnings", packed.pack, packed.verify
                )
                self.main.say(
                    f"✓ packed and verified {cell(packed.path)}"
                    + (f", with {len(warned)} warning(s)" if warned else ""),
                    ORANGE if warned else GREEN,
                )
            else:
                self.session.remember({"package_built": None})
                failure = packed.failure
                if failure is not None:
                    what = "verify" if failure is packed.verify else "pack"
                    self.main.failed(failure, prefix=f"{what} failed: ")
                    self._show_problems(f"{what} {folder.plugin_id}: failed", failure)
            self.reload()
            self.refresh_bindings_soon()

        self.main.run_work(work, busy="packing", done=done)

    def action_upload(self) -> None:
        package = self._package()
        folder = self.session.folder
        if package is None or folder is None:
            return
        if self.session.account is None:
            self.main.say("not signed in — press S to sign in", RED)
            return

        def done(result: CommandResult) -> None:
            if not result.ok:
                self.main.failed(result)
                return
            release = lookup(result.data, "release_id")
            state = lookup(result.data, "state")
            self.session.remember(
                {
                    "uploaded_release": cell(release),
                    "uploaded_version": folder.version,
                    "uploaded_release_state": cell(state),
                }
            )
            self.main.say(
                f"uploaded {cell(folder.plugin_id)} {cell(folder.version)}: build {cell(release)}"
            )
            self.reload()
            self.main.show_build(folder.plugin_id, cell(release), folder.version, cell(state))

        self.main.run(["market", "dev", "upload", package], busy="uploading", done=done)


# --- Plugins ------------------------------------------------------------------------------------

PLUGIN_TABS = ("Builds", "Listing", "Versions")
RELEASE_TABS = ("Findings", "Permissions", "Diff", "Files", "Log")
"""A build's details, for its developer (`market dev builds <tab>`) and for a reviewer
(`market admin releases <tab>`), in one order."""
LIST, PLUGIN, BUILD = "list", "plugin", "build"


class PluginsView(MarketView):
    NAME = "Plugins"
    BINDINGS = [
        Binding("right_square_bracket", "tab(1)", "tabs", key_display="← → [ ]"),
        Binding("left_square_bracket", "tab(-1)", "tabs", show=False),
        Binding("n", "new_version", "new version"),
        Binding("b", "choose_build", "build"),
        Binding("e", "edit_whats_new", "what's new"),
        Binding("c", "rename_version", "rename"),
        Binding("s", "submit_version", "submit"),
        Binding("w", "withdraw_version", "withdraw"),
        Binding("x", "delete_version", "delete"),
        Binding("e", "edit_draft", "edit draft"),
        Binding("m", "add_media", "add media"),
        Binding("x", "delete_media", "delete media"),
        Binding("s", "submit_listing", "submit listing"),
        Binding("d", "discard", "discard draft"),
        Binding("D", "deprecate", "deprecate"),
        Binding("U", "undeprecate", "undeprecate"),
        Binding("r", "reload", "refresh"),
        Binding("escape", "back", "back"),
    ]

    def __init__(self, main: "MainScreen"):
        super().__init__(main)
        self.level = LIST
        self.plugin: str | None = None
        self.build: Row | None = None
        self.listing: dict[str, Any] = {}
        # The builds the market has for the plugin, which may be more than its view's first page.
        self.builds_count = 0
        self.market_has_versions: bool | None = None
        """Whether the market keeps versions (`market dev plugins show` lists them); False for an
        older one, whose Versions tab shows the Store page's published versions; None before the
        plugin's versions are read."""
        self.versions: list[dict[str, Any]] = []
        """The plugin's versions as last read (a market that keeps them)."""
        self._watching: set[tuple[str, int]] = set()
        """(release, account generation) of each build followed: a switch of account begins
        new watches while the old ones end."""
        self._pending_select: str | None = None

    def compose(self) -> ComposeResult:
        yield Table(["PLUGIN", "NAME", "LATEST", "STATE"], id="plugin-list")
        with Vertical(id="plugin"):
            yield Tabs(PLUGIN_TABS, id="plugin-tabs")
            yield Table(
                ["VERSION", "NUMBER", "STATE", "UPLOADED", "USED BY", "RELEASE ID"], id="builds"
            )
            with Vertical(id="listing"):
                yield TextPane(id="listing-text", can_focus=False)
                yield Table(["IMAGE SHA256", "TYPE", "SIZE", "FITS"], id="media", empty="no images")
            yield Table(
                ["VERSION", "STATE", "BUILD", "PUBLISHED", "STORE PAGE", "NOTE"], id="versions"
            )
        with Vertical(id="build"):
            yield Tabs(RELEASE_TABS, id="build-tabs")
            yield TextPane(id="build-text")

    def on_mount(self) -> None:
        self._show_level()

    def title(self) -> str:
        parts = [self.NAME]
        if self.level != LIST and self.plugin:
            parts.append(cell(self.plugin))
            parts.append(self.query_one("#plugin-tabs", Tabs).current)
        if self.level == BUILD and self.build is not None:
            version, number = self.build.cells[0], self.build.cells[1]
            label = version if number == "-" else f"{version} ({number})"
            parts.append(f"{label} {self.query_one('#build-tabs', Tabs).current}")
        return CRUMB.join(parts)

    def enter_hint(self) -> str | None:
        if self.level == LIST:
            return "open plugin"
        if self.level == PLUGIN and self._tab() == "Builds":
            return "build details"
        return None

    def focus_target(self) -> Widget:
        if self.level == LIST:
            return self.query_one("#plugin-list", Table).rows
        if self.level == BUILD:
            return self.query_one("#build-text", TextPane)
        return {
            "Builds": self.query_one("#builds", Table).rows,
            "Listing": self.query_one("#media", Table).rows,
            "Versions": self.query_one("#versions", Table).rows,
        }[self._tab()]

    def _tab(self) -> str:
        return self.query_one("#plugin-tabs", Tabs).current

    def has_tabs(self) -> bool:
        return self.level in (PLUGIN, BUILD)

    def _show_level(self) -> None:
        self.query_one("#plugin-list").display = self.level == LIST
        self.query_one("#plugin").display = self.level == PLUGIN
        self.query_one("#build").display = self.level == BUILD
        tab = self._tab()
        self.query_one("#builds").display = tab == "Builds"
        self.query_one("#listing").display = tab == "Listing"
        self.query_one("#versions").display = tab == "Versions"
        if self.main.work_has_focus():
            self.focus_target().focus()
        self.refresh_bindings_soon()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if not self.is_mounted:
            return True
        tab = self._tab()
        on_listing = self.level == PLUGIN and tab == "Listing"
        on_versions = self.level == PLUGIN and tab == "Versions"
        version = self._version() if on_versions else None

        def allows(action: str) -> bool:
            return version is not None and version_allows(version, action)

        rules = {
            "tab": self.has_tabs(),
            "new_version": on_versions
            and self.market_has_versions is True
            and unreleased_version(self.versions) is None,
            "choose_build": allows("edit"),
            "edit_whats_new": allows("edit"),
            "rename_version": allows("rename"),
            "submit_version": allows("submit"),
            "withdraw_version": allows("withdraw"),
            "delete_version": allows("delete"),
            "edit_draft": on_listing,
            "add_media": on_listing,
            "delete_media": on_listing and self.query_one("#media", Table).current is not None,
            # Only a market older than pages going with versions takes a page on its own; on
            # a current one the page's draft goes with the next version's submit.
            "submit_listing": on_listing
            and self.market_has_versions is False
            and unsent_page(self.listing) is not None,
            "discard": on_listing and bool(self.listing.get("open")),
            "deprecate": allows("deprecate"),
            "undeprecate": allows("undeprecate"),
            "back": self.level != LIST,
            "reload": True,
        }
        return rules.get(action, True) and (self.signed_in() or action in ("back", "reload"))

    # --- loading -------------------------------------------------------------------------------

    def reload(self, fresh: bool = False) -> None:
        if not self.signed_in():
            self.not_signed_in(self.query_one("#plugin-list", Table))
            return
        if self.level == LIST:
            self._load_plugins(fresh=fresh)
        elif self.level == PLUGIN:
            self._load_plugin(fresh=fresh)
        else:
            self._load_build_tab(fresh=fresh)

    def action_reload(self) -> None:
        self.main.action_reload()

    def _load_plugins(self, *, fresh: bool = False) -> None:
        def done(result: CommandResult) -> None:
            table = self.query_one("#plugin-list", Table)
            if not result.ok:
                table.set_rows([])
                table.set_empty(presenting.failure_lines(result)[0])
                self.main.failed(result)
                return
            table.set_empty("no plugins yet: upload one from Folder")
            table.set_rows(
                [
                    Row(
                        cell(row.get("id")),
                        (
                            cell(row.get("id")),
                            cell(row.get("name")),
                            cell(row.get("latest_version") or row.get("latest_release")),
                            cell(row.get("state")),
                        ),
                        data=row,
                    )
                    for row in results(lookup(result.data, "plugins"))
                ]
            )

        self.main.view(market_views.PLUGINS, busy="loading plugins", done=done, fresh=fresh)

    def _view_path(self) -> str:
        """The open plugin's view: every tab of it, and what its writes answer with."""
        assert self.plugin is not None
        return market_views.plugin_view(self.plugin)

    def _load_plugin(
        self, *, fresh: bool = False, select: str | None = None, announce: bool = False
    ) -> None:
        """Draw the open plugin's Builds, Listing and Versions from its one view. `select`: the
        version to select. `announce`: say the plugin's `attention` too (when the person opens
        Versions, not after their own change, whose outcome it would hide)."""
        plugin = self.plugin
        assert plugin is not None

        def done(result: CommandResult) -> None:
            if self.plugin == plugin:
                self._draw_plugin(result, select=select, announce=announce)

        if not self.main.view(self._view_path(), busy="loading the plugin", done=done, fresh=fresh):
            table = self.query_one("#builds", Table)
            if not table.all_rows:
                table.set_empty("not loaded: another command is running; ctrl+r loads it")

    def _draw_plugin(
        self, result: CommandResult, *, select: str | None = None, announce: bool = False
    ) -> None:
        builds = self.query_one("#builds", Table)
        versions = self.query_one("#versions", Table)
        if not result.ok:
            failure = presenting.failure_lines(result)[0]
            for table in (builds, versions, self.query_one("#media", Table)):
                table.set_rows([])
                table.set_empty(failure)
            self.query_one("#listing-text", TextPane).show(result_lines(result))
            self.main.failed(result)
            return
        view = result.data if isinstance(result.data, dict) else {}
        listing = view.get("listing")
        self.listing = listing if isinstance(listing, dict) else {}
        listed_versions = lookup(view, "plugin.versions")
        self.market_has_versions = isinstance(listed_versions, list)
        self.versions = results(listed_versions) if self.market_has_versions else []
        self._draw_builds(view)
        self._draw_listing("listing" in view)
        if self.market_has_versions:
            versions.set_empty("no versions: n makes one")
            versions.set_rows(
                [self._version_row(version) for version in self.versions], select=select
            )
        else:
            # A market older than versions: the Store page's published versions.
            versions.set_empty("no published versions")
            versions.set_rows(
                [self._version_row(version) for version in results(self.listing.get("versions"))],
                select=select,
            )
        attention = lookup(view, "plugin.attention")
        if announce and isinstance(attention, dict) and attention.get("message"):
            red = attention.get("kind") in ATTENTION_RED
            self.main.say(cell(attention.get("message")), RED if red else ORANGE)
        self.refresh_bindings_soon()

    def _draw_builds(self, view: dict[str, Any]) -> None:
        table = self.query_one("#builds", Table)
        if "builds" not in view:
            self.builds_count = 0
            table.set_rows([])
            table.set_empty("this credential cannot read the plugin's builds")
            return
        table.set_empty("no builds: upload one from Folder")
        rows = results(view.get("builds"))
        count = lookup(view, "builds.count")
        self.builds_count = count if isinstance(count, int) else len(rows)
        table.set_rows([self._build_row(row) for row in rows], select=self._pending_select)
        self._pending_select = None
        for row in table.all_rows:
            if still_checked(row.data.get("state")):
                self.watch_build(row.key)

    def _build_row(self, row: dict[str, Any]) -> Row:
        state = row.get("state")
        used_by = lookup(row, "used_by.version")
        return Row(
            cell(row.get("release_id")),
            (
                cell(row.get("version")),
                cell(row.get("number")),
                cell(state),
                when(row.get("uploaded_at")),
                f"{cell(used_by)} {cell(lookup(row, 'used_by.state'))}" if used_by else "-",
                cell(row.get("release_id")),
            ),
            mark=state_mark(state),
            data=dict(row),
        )

    def _draw_listing(self, readable: bool) -> None:
        pane = self.query_one("#listing-text", TextPane)
        media = self.query_one("#media", Table)
        if not readable:
            pane.show("this credential cannot read the Store page", style=DIM)
            media.set_rows([])
            return
        pane.show(self._listing_text())
        media.set_rows(
            [
                Row(
                    cell(item.get("sha256")),
                    (
                        cell(item.get("sha256")),
                        cell(item.get("media_type")),
                        cell(item.get("size")),
                        ", ".join(cell(fit) for fit in item.get("fits") or []),
                    ),
                    data=item,
                )
                for item in results(self.listing.get("media"))
            ]
        )

    def _version_row(self, version: dict[str, Any]) -> Row:
        """A version's row, from the plugin's `versions` or from an older market's Store page
        (`version`, `deprecation`; published versions only)."""
        name = cell(version.get("name") or version.get("version"))
        state = version.get("state") or "released"
        deprecated = version.get("deprecated") or version.get("deprecation")
        build = version.get("build")
        note = (
            lookup(version, "rejection.reason")
            or lookup(version, "revoked.reason")
            or lookup(version, "deprecated.message")
            or lookup(version, "deprecation.message")
        )
        if not note and state == "cannot_be_published":
            note = "never published: the key that signed its build was revoked"
        page = version.get("page")
        page_text = (
            f"#{cell(page.get('number'))} {cell(page.get('state'))}"
            if isinstance(page, dict)
            else "-"
        )
        return Row(
            name,
            (
                name,
                cell(state) + (" · deprecated" if deprecated else ""),
                build_label({**build, "version": name}) if isinstance(build, dict) else "-",
                when(version.get("published_at")),
                page_text,
                cell(note) if note else "",
            ),
            mark=FAILED if deprecated or state == "rejected" else state_mark(state),
            data={**version, "name": name, "state": state, "deprecated": deprecated},
        )

    def _listing_text(self) -> Text:
        text = Text()
        listed = self.listing.get("listed") is True
        text.append_text(mark(OK if listed else NONE))
        text.append(
            " listed in the Store\n" if listed else " not listed in the Store\n", style=BODY
        )
        published = self.listing.get("published")
        draft = self.listing.get("open")
        text.append("published  ", style=DIM)
        text.append(("yes" if published else "nothing yet") + "\n", style=BODY)
        text.append("draft      ", style=DIM)
        if isinstance(draft, dict):
            text.append(
                f"#{cell(draft.get('number'))} {cell(draft.get('state'))}, edited {when(draft.get('edited_at'))}\n",
                style=BODY,
            )
            if self.market_has_versions is True:
                text.append("           ", style=DIM)
                text.append(self._draft_goes(draft) + "\n", style=BODY)
        else:
            text.append("none: e starts one\n", style=BODY)
        return text

    def _draft_goes(self, draft: dict[str, Any]) -> str:
        """Where the page's draft goes, on a market where a page is reviewed with a version."""
        number = draft.get("number")
        if draft.get("state") == "in_review":
            going = next(
                (version for version in self.versions if lookup(version, "page.number") == number),
                None,
            )
            if going is not None:
                return f"in review with version {cell(going.get('name'))}"
            return "in review"
        return "goes to review with your next version: s on Versions submits it"

    def _version(self) -> dict[str, Any] | None:
        row = self.query_one("#versions", Table).current
        return row.data if row is not None else None

    def build_row(self) -> Row | None:
        return self.query_one("#builds", Table).current

    # --- moving -------------------------------------------------------------------------------

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if self.level == LIST:
            row = self.query_one("#plugin-list", Table).current
            if row is not None:
                self.open_plugin(row.key)
        elif self.level == PLUGIN and self._tab() == "Builds":
            row = self.build_row()
            if row is not None:
                self.build = row
                self.level = BUILD
                self._show_level()
                self._load_build_tab()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.refresh_bindings_soon()

    def open_plugin(self, plugin: str, *, select: str | None = None) -> None:
        self.plugin = plugin
        self.market_has_versions = None
        self.versions = []
        # The Store page read during this visit only: another plugin's revision is never sent.
        self.listing = {}
        self.level = PLUGIN
        self._pending_select = select
        self.query_one("#plugin-tabs", Tabs).show_tab("Builds")
        self.query_one("#builds", Table).set_rows([], select=None)
        self._show_level()
        self._load_plugin()

    def action_tab(self, by: int) -> None:
        if self.level == PLUGIN:
            self.query_one("#plugin-tabs", Tabs).step(by)
            self._show_level()
            # One view holds every tab: drawn again from the kept copy, or read once it is old.
            self._load_plugin(announce=self._tab() == "Versions")
        elif self.level == BUILD:
            self.query_one("#build-tabs", Tabs).step(by)
            self.refresh_bindings_soon()
            self._load_build_tab()

    def action_back(self) -> None:
        self.back()

    def back(self) -> bool:
        if self.level == BUILD:
            self.level = PLUGIN
        elif self.level == PLUGIN:
            self.level = LIST
            self._load_plugins()
        else:
            return False
        self._show_level()
        return True

    def _load_build_tab(self, *, fresh: bool = False) -> None:
        build = self.build
        assert build is not None
        tabs = self.query_one("#build-tabs", Tabs)
        tab = tabs.current
        pane = self.query_one("#build-text", TextPane)

        def done(result: CommandResult) -> None:
            if self.build is build and self.level == BUILD and tabs.current == tab:
                pane.show(result_lines(result))

        pane.show("loading...", style=DIM)
        command = ["market", "dev", "builds", tab.lower(), build.key]
        if not self.main.read(command, busy=f"loading {tab.lower()}", done=done, fresh=fresh):
            self.not_loaded(pane)

    # --- watching -------------------------------------------------------------------------------

    def watch_build(self, release: str, state: str | None = None) -> None:
        """Follow a build still in the market check, updating its row and the folder's memory
        of it, until it leaves the check, the account changes (`MainScreen.account_changed`
        follows it again as the new one) or the UI closes."""
        main = self.main
        generation = main.account_generation
        key = (release, generation)
        if key in self._watching:
            return
        self._watching.add(key)
        first = CommandResult((), 0, data={"state": state or "checking"})
        session = self.session

        def ended() -> bool:
            # A watch belongs to the account it began under: switching account ends it.
            return main.closing.is_set() or main.account_generation != generation

        # Asked as the account the watch began under, even if another is chosen meanwhile.
        words = session.with_market(["market", "dev", "builds", "status", release])

        def ask() -> CommandResult:
            return session.runner(words, listener=self.main.listener)

        def seen(result: CommandResult) -> None:
            self.main.from_thread(self._seen, release, result, generation)

        def work() -> None:
            engine.watch(
                ask,
                first,
                BUILD_CHECK,
                listener=self.main.listener,
                stopped=ended,
                seen=seen,
            )

        def finished() -> None:
            self._watching.discard(key)

        self.main.watch(f"build {release} #{generation}", work, finished)

    def _seen(self, release: str, result: CommandResult, generation: int) -> None:
        if generation != self.main.account_generation:
            return
        if not result.ok:
            # The build's state is unknown, not changed: what is remembered of it stays.
            self.main.failed(result, prefix=f"build {cell(release)}: ")
            return
        state = cell(lookup(result.data, "state"))
        if self.session.values().get("uploaded_release") == release:
            self.session.remember({"uploaded_release_state": state})
        table = self.query_one("#builds", Table)
        rows = [
            self._build_row({**row.data, "state": state}) if row.key == release else row
            for row in table.all_rows
        ]
        if rows:
            table.set_rows(rows)
        if not still_checked(state):
            # The market check ended: the plugin views read while it ran are out of date. The
            # row above already shows its state, so `b` offers it at once.
            self.main.expire_views(market_views.PLUGINS)
            colour = GREEN if state == "ready" else RED
            self.main.say(f"build {cell(release)} is {state}", colour)
        self.refresh_bindings_soon()

    # --- reloading ------------------------------------------------------------------------------

    def _then_reload(self, what: str) -> Callable[[CommandResult], None]:
        """After a change: say its outcome, then draw the plugin again from the view the
        change answered with (read again only when it brought none)."""

        def done(result: CommandResult) -> None:
            if not result.ok:
                self.main.failed(result)
                if result.code in CHANGED_MEANWHILE:
                    self.main.say(
                        f"{presenting.text(result.code)}: it changed meanwhile: shown again, "
                        "try again",
                        RED,
                    )
                    self._load_plugin()
                return
            pending = presenting.pending_action_line(result.data)
            self.main.say(pending or f"✓ {what}", GREEN)
            self._load_plugin()

        return done

    def _write(
        self, command: Sequence[str], *, busy: str, done: Callable[[CommandResult], None]
    ) -> bool:
        """One request for a change of the open plugin, answered with its view."""
        return self.main.run(command, busy=busy, done=done, view=self._view_path())

    # --- listing ------------------------------------------------------------------------------

    def _revision(self) -> list[str]:
        """`--revision` of the Store page the person saw during this visit of the plugin: a page
        changed since is refused (`revision_conflict`) instead of overwritten. None read: no
        `--revision`, and the command reads the current one."""
        revision = self.listing.get("revision")
        if isinstance(revision, int) and not isinstance(revision, bool):
            return ["--revision", str(revision)]
        return []

    def action_edit_draft(self) -> None:
        self._edit_draft(None)

    def _edit_draft(self, kept: str | None) -> None:
        """Edit the Store page draft in $EDITOR and save it, with the revision shown. `kept`: the
        file holding an edit refused because the page changed meanwhile, opened instead."""
        plugin = self.plugin
        assert plugin is not None
        if self.main.refused_while_busy():
            self._say_kept(kept)
            return
        revision = self._revision()
        content = (
            lookup(self.listing, "open.content") or lookup(self.listing, "published.content") or {}
        )

        def problem(edited: str) -> str | None:
            try:
                draft = json.loads(edited)
            except json.JSONDecodeError as error:
                return f"not saved: the draft is not JSON: {cell(error)}"
            return "the draft is unchanged: nothing saved" if draft == content else None

        saved = (
            "draft saved: it goes to review with your next version"
            if self.market_has_versions is True
            else "draft saved"
        )
        self._edit_and_save(
            json.dumps(content, indent=2, ensure_ascii=False) + "\n",
            kept,
            _Edit(
                suffix=".json",
                prefix="epicstaff-draft-",
                instead="`:market dev listing draft`",
                problem=problem,
                command=lambda name: [
                    *("market", "dev", "listing", "draft", plugin, "--file", name),
                    *revision,
                ],
                busy="saving the draft",
                then=self._then_reload(saved),
                again=self._edit_draft,
            ),
        )

    def _edit_and_save(self, before: str, kept: str | None, edit: "_Edit") -> None:
        """Open `before` (or the kept edit) in $EDITOR, write the edit to a file and send it in
        one request. Refused because it changed meanwhile, the edit stays in its file and the
        person is offered to open it again on top of what is there now."""
        start = before
        if kept is not None:
            try:
                start = Path(kept).read_text(encoding="utf-8")
            except OSError as error:
                self.main.say(f"cannot read your edit back from {kept}: {cell(error)}", RED)
                return
        edited = self.main.edit_text(start, edit.suffix, instead=edit.instead)
        if edited is None:
            self._say_kept(kept)
            return
        problem = edit.problem(edited)
        if problem is not None:
            unsendable = problem.startswith("not saved")
            self.main.say(problem, RED if unsendable else DIM)
            if kept is not None and unsendable:
                Path(kept).write_text(edited, encoding="utf-8")
                self._say_kept(kept)
            elif kept is not None:
                Path(kept).unlink(missing_ok=True)
            return
        try:
            if kept is None:
                handle, name = tempfile.mkstemp(suffix=edit.suffix, prefix=edit.prefix)
                os.close(handle)
            else:
                name = kept
            Path(name).write_text(edited, encoding="utf-8")
        except OSError as error:
            self.main.say(f"not saved: cannot write the edit: {cell(error)}", RED)
            return

        def done(result: CommandResult) -> None:
            edit.then(result)
            if not result.ok and result.code in CHANGED_MEANWHILE:
                self._offer_edit_again(name, edit.again)
            else:
                Path(name).unlink(missing_ok=True)

        if not self._write(edit.command(name), busy=edit.busy, done=done):
            self._say_kept(name if kept is not None else None)
            if kept is None:
                Path(name).unlink(missing_ok=True)

    def _offer_edit_again(self, name: str, again: Callable[[str], None]) -> None:
        self.main.confirm(
            "Changed meanwhile",
            "Open your edit again, on top of what is there now?",
            lambda: again(name),
            consequence=f"Your edit is kept in {name}; it is sent with the current revision.",
            runs=False,
        )

    def _say_kept(self, kept: str | None) -> None:
        if kept is not None:
            self.main.say(f"your edit is kept in {kept}", ORANGE)

    def action_add_media(self) -> None:
        plugin = self.plugin
        assert plugin is not None
        argument = self.session.catalog.get("market dev listing media add").argument("kind")
        kinds = list(argument.choices or ()) if argument is not None else []

        def add(values: dict[str, Any]) -> None:
            command = [
                "market",
                "dev",
                "listing",
                "media",
                "add",
                plugin,
                os.path.expanduser(values["file"].strip()),
                "--kind",
                values["kind"],
            ]
            self._write(command, busy="uploading the image", done=self._then_reload("image added"))

        self.main.popup(
            "Add an image",
            [
                Ask("file", "The image file (PNG, JPEG or WebP):", complete=paths),
                Pick(
                    "kind",
                    "What the image is on the Store page:",
                    choices(kinds),
                    default="screenshot",
                ),
            ],
            add,
        )

    def action_delete_media(self) -> None:
        row = self.query_one("#media", Table).current
        plugin = self.plugin
        if row is None or plugin is None:
            return
        self.main.confirm(
            "Delete an image",
            f"Delete image {row.key[:12]}… from the Store page of {cell(plugin)}?",
            lambda: self._write(
                ["market", "dev", "listing", "media", "delete", plugin, row.key],
                busy="deleting the image",
                done=self._then_reload("image deleted"),
            ),
            consequence="The image is deleted from the market; this cannot be undone.",
            destructive=True,
        )

    def action_submit_listing(self) -> None:
        plugin = self.plugin
        assert plugin is not None
        self.main.confirm(
            "Submit the Store page",
            f"Submit the Store page draft of {cell(plugin)} for review?",
            lambda: self._write(
                ["market", "dev", "listing", "submit", plugin, *self._revision()],
                busy="submitting the draft",
                done=self._then_reload("draft submitted"),
            ),
            consequence="An administrator reviews the draft; the page changes once approved.",
        )

    def action_discard(self) -> None:
        plugin = self.plugin
        assert plugin is not None
        self.main.confirm(
            "Discard the draft",
            f"Discard the Store page draft of {cell(plugin)}?",
            lambda: self._write(
                ["market", "dev", "listing", "discard", plugin, *self._revision()],
                busy="discarding the draft",
                done=self._then_reload("draft discarded"),
            ),
            consequence="The draft's changes are lost; what is published stays.",
            destructive=True,
        )

    # --- versions ----------------------------------------------------------------------------

    def _version_command(
        self, plugin: str, version: dict[str, Any], action: str, *words: str
    ) -> list[str]:
        """`market dev versions <action> <plugin> <version> <words>` for the version selected
        when the person pressed the key (not the one selected when they answer), with the
        revision they saw: a version changed since is refused, not overwritten."""
        command = ["market", "dev", "versions", action, plugin, version["name"], *words]
        revision = version.get("revision")
        if isinstance(revision, int) and not isinstance(revision, bool):
            command += ["--revision", str(revision)]
        return command

    def _then_versions(
        self, what: str | Callable[[CommandResult], str], select: str | None = None
    ) -> Callable[[CommandResult], None]:
        """After a version change: say its outcome (`what`, or `what(result)`), then draw the
        versions again from the view it answered with; a change refused because the version
        changed meanwhile draws the fresh view the refusal brought."""

        def done(result: CommandResult) -> None:
            if not result.ok:
                self.main.failed(result)
                if result.code in CHANGED_MEANWHILE:
                    self.main.say(
                        f"{presenting.text(result.code)}: it changed meanwhile: shown again, "
                        "try again",
                        RED,
                    )
                    self._load_plugin(select=select)
                return
            said = what(result) if callable(what) else what
            if lookup(result.data, "build_cleared") is True:
                what_now = f"{said}; its build was of another version: b chooses one"
            else:
                what_now = said
            self.main.say(f"✓ {what_now}", GREEN)
            self._load_plugin(select=select)

        return done

    def _with_builds(self, then: Callable[[list[dict[str, Any]]], None]) -> None:
        """Ask the person about the plugin's builds as shown: the plugin's view, with the states
        the builds being watched reached since. When the view holds only the first page of more,
        every build is read (`builds list --all`, kept like a view), the shown states on top."""
        shown = [row.data for row in self.query_one("#builds", Table).all_rows]
        if self.builds_count <= len(shown):
            then(shown)
            return
        plugin = self.plugin
        assert plugin is not None

        def done(result: CommandResult) -> None:
            if not result.ok:
                self.main.failed(result)
                return
            if self.plugin != plugin:
                return
            watched = {cell(build.get("release_id")): build for build in shown}
            every = results(result.data)
            then([watched.get(cell(build.get("release_id")), build) for build in every])

        self.main.read(
            ["market", "dev", "builds", "list", plugin, "--all"],
            busy="reading every build",
            done=done,
        )

    def _build_choice_list(self, ready: dict[str, dict[str, Any]], none_help: str) -> list[Choice]:
        return [
            *(
                Choice(label, f"uploaded {when(build.get('uploaded_at'))}")
                for label, build in ready.items()
            ),
            Choice(NO_BUILD, none_help),
        ]

    def action_new_version(self) -> None:
        plugin = self.plugin
        assert plugin is not None

        def ask(builds: list[dict[str, Any]]) -> None:
            ready = build_choices(builds, None)

            def suggested_name(values: dict[str, Any]) -> str:
                build = ready.get(values.get("build", ""))
                return version_core(build.get("version")) if build else ""

            def create(values: dict[str, Any]) -> None:
                name = values["name"].strip()
                command = ["market", "dev", "versions", "create", plugin, name]
                build = ready.get(values["build"])
                if build is not None:
                    command += ["--build", cell(build.get("release_id"))]
                if values["whats_new"].strip():
                    command += ["--whats-new", values["whats_new"].strip()]
                self._write(
                    command,
                    busy="creating the version",
                    done=self._then_versions(f"{cell(plugin)} {cell(name)} created", name),
                )

            self.main.popup(
                "New version",
                [
                    Pick(
                        "build",
                        "Its build: a ready build that no other version chose",
                        self._build_choice_list(ready, "choose one later with b"),
                    ),
                    Ask("name", "The version's name, such as 2.1.0:", value=suggested_name),
                    Ask(
                        "whats_new",
                        "What's new, for its users (e edits it in $EDITOR later):",
                        optional=True,
                    ),
                ],
                create,
            )

        self._with_builds(ask)

    def action_choose_build(self) -> None:
        version = self._version()
        plugin = self.plugin
        if version is None or plugin is None:
            return
        name = version["name"]
        current = lookup(version, "build.release_id")

        def ask(builds: list[dict[str, Any]]) -> None:
            ready = build_choices(builds, name)
            if not ready and not current:
                self.main.say(f"no ready build of {name}: upload one from Folder", RED)
                return

            def choose(values: dict[str, Any]) -> None:
                build = ready.get(values["build"])
                words = ["--build", cell(build.get("release_id"))] if build else ["--no-build"]
                self._write(
                    self._version_command(plugin, version, "set", *words),
                    busy="choosing the build",
                    done=self._then_versions(f"{name}: build chosen", name),
                )

            chosen = next(
                (label for label, build in ready.items() if build.get("release_id") == current),
                None,
            )
            self.main.popup(
                f"Build of {name}",
                [
                    Pick(
                        "build",
                        f"The build {name} is submitted with:",
                        self._build_choice_list(ready, "clear the build chosen"),
                        default=chosen,
                    )
                ],
                choose,
            )

        self._with_builds(ask)

    def action_edit_whats_new(self) -> None:
        self._edit_whats_new(None)

    def _edit_whats_new(self, kept: str | None) -> None:
        """Edit the selected version's What's new in $EDITOR and save it, with the revision
        shown. `kept`: the file holding an edit refused because the version changed meanwhile."""
        version = self._version()
        plugin = self.plugin
        if version is None or plugin is None or self.main.refused_while_busy():
            self._say_kept(kept)
            return
        name = version["name"]
        before = version.get("whats_new") if isinstance(version.get("whats_new"), str) else ""
        self._edit_and_save(
            before,
            kept,
            _Edit(
                suffix=".md",
                prefix="epicstaff-whats-new-",
                instead=f"`:market dev versions set {cell(plugin)} {name} --whats-new-file`",
                problem=lambda edited: (
                    "What's new is unchanged: nothing saved" if edited == before else None
                ),
                command=lambda file_name: self._version_command(
                    plugin, version, "set", "--whats-new-file", file_name
                ),
                busy="saving What's new",
                then=self._then_versions(f"{name}: What's new saved", name),
                again=self._edit_whats_new,
            ),
        )

    def action_rename_version(self) -> None:
        version = self._version()
        plugin = self.plugin
        if version is None or plugin is None:
            return
        name = version["name"]

        def rename(new_name: str) -> None:
            new_name = new_name.strip()
            self._write(
                self._version_command(plugin, version, "rename", new_name),
                busy="renaming",
                done=self._then_versions(f"{name} renamed {cell(new_name)}", new_name),
            )

        self.main.ask(
            "Rename a version", f"The new name of {cell(self.plugin)} {name}:", rename, value=name
        )

    def action_submit_version(self) -> None:
        version = self._version()
        plugin = self.plugin
        if version is None or plugin is None:
            return
        name = version["name"]
        number = lookup(version, "build.number")
        with_build = f" with build ({cell(number)})" if number is not None else ""

        def outcome(result: CommandResult) -> str:
            what = f"{cell(plugin)} {name} submitted for review"
            if not isinstance(result.data, dict) or "page" not in result.data:
                return what  # a market older than pages going with versions
            page = result.data.get("page")
            if isinstance(page, dict):
                return f"{what}; Store page draft #{cell(page.get('number'))} went with it"
            return f"{what}; no Store page changes went with it"

        submitted = self._then_versions(outcome, name)

        # What of the Store page goes with it, as the plugin's view shows the page; none read
        # (a token without `listing:read`): it is not known.
        page = self.listing if self.listing else None
        self.main.confirm(
            "Submit for review",
            f"Submit {cell(plugin)} {name}{with_build} for review?",
            lambda: self._write(
                self._version_command(plugin, version, "submit"),
                busy="submitting",
                done=submitted,
            ),
            consequence=f"{store_page_going(page)} An administrator reviews them together; "
            "the version is published once approved.",
        )

    def action_withdraw_version(self) -> None:
        version = self._version()
        plugin = self.plugin
        if version is None or plugin is None:
            return
        name = version["name"]
        self.main.confirm(
            "Withdraw from review",
            f"Take {cell(self.plugin)} {name} out of review?",
            lambda: self._write(
                self._version_command(plugin, version, "withdraw"),
                busy="withdrawing",
                done=self._then_versions(f"{name} withdrawn from review", name),
            ),
            consequence="The review stops and the version is a draft again; submit it to restart.",
        )

    def action_delete_version(self) -> None:
        version = self._version()
        plugin = self.plugin
        if version is None or plugin is None:
            return
        name = version["name"]
        self.main.confirm(
            "Delete a version",
            f"Delete the draft version {cell(self.plugin)} {name}?",
            lambda: self._write(
                self._version_command(plugin, version, "delete"),
                busy="deleting the version",
                done=self._then_versions(f"{name} deleted"),
            ),
            consequence="The version is deleted; its builds stay, for another version to choose.",
            destructive=True,
        )

    def _then_deprecation(self, what: str) -> Callable[[CommandResult], None]:
        """After a deprecation changes the Store page: the plugin drawn again from the view it
        answered with, which holds the page's revision the next change sends."""
        return self._then_reload(what)

    def action_deprecate(self) -> None:
        version = self._version()
        plugin = self.plugin
        if version is None or plugin is None:
            return
        name = version["name"]
        self.main.ask(
            "Deprecate a version",
            f"Deprecate {cell(plugin)} {name}. The message its users see:",
            lambda message: self._write(
                [
                    "market",
                    "dev",
                    "versions",
                    "deprecate",
                    plugin,
                    name,
                    "--message",
                    message,
                    *self._revision(),
                ],
                busy="deprecating",
                done=self._then_deprecation(f"{name} deprecated"),
            ),
        )

    def action_undeprecate(self) -> None:
        version = self._version()
        plugin = self.plugin
        if version is None or plugin is None:
            return
        name = version["name"]
        self.main.confirm(
            "Undeprecate a version",
            f"Withdraw the deprecation of {cell(plugin)} {name}?",
            lambda: self._write(
                ["market", "dev", "versions", "undeprecate", plugin, name, *self._revision()],
                busy="withdrawing the deprecation",
                done=self._then_deprecation(f"{name} no longer deprecated"),
            ),
            consequence="Its users no longer see the deprecation message.",
        )


# --- Keys ---------------------------------------------------------------------------------------


class KeysView(MarketView):
    NAME = "Keys"
    BINDINGS = [
        Binding("n", "new", "new key"),
        Binding("r", "register", "register"),
        Binding("x", "revoke", "revoke"),
        Binding("R", "show_revoked", "show revoked"),
        Binding("escape", "back", "back"),
    ]

    def __init__(self, main: "MainScreen"):
        super().__init__(main)
        self.uploads = False
        self.revoked: RevokedRows | None = None

    def compose(self) -> ComposeResult:
        yield Table(["LABEL", "PURPOSE", "STATE", "KEY ID", "FILE"], empty="no keys: n makes one")
        yield TextPane(id="key-uploads")

    def on_mount(self) -> None:
        self.query_one("#key-uploads").display = False
        self.revoked = RevokedRows(self.query_one(Table), revoked_key, "revoked")

    def enter_hint(self) -> str | None:
        return "uploads" if not self.uploads else None

    def binding_description(self, action: str) -> str | None:
        if action == "show_revoked" and self.revoked is not None:
            return self.revoked.description()
        return None

    def hidden(self) -> None:
        if self.revoked is not None:
            self.revoked.reset()

    def action_show_revoked(self) -> None:
        if self.revoked is not None:
            self.revoked.toggle()
            self.refresh_bindings_soon()

    def focus_target(self) -> Widget:
        return self.query_one("#key-uploads") if self.uploads else self.query_one(Table).rows

    def _row(self) -> Row | None:
        return self.query_one(Table).current

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if not self.is_mounted:
            return True
        row = self._row()
        data = row.data if row is not None else {}
        rules = {
            "register": not self.uploads
            and self.signed_in()
            and bool(data.get("file"))
            and not data.get("id"),
            "revoke": not self.uploads
            and self.signed_in()
            and bool(data.get("id"))
            and data.get("state") != "revoked",
            "back": self.uploads,
            "new": not self.uploads,
            "show_revoked": not self.uploads
            and self.revoked is not None
            and (self.revoked.showing or self.revoked.hidden_count > 0),
        }
        return rules.get(action, True)

    def reload(self, fresh: bool = False) -> None:
        local = self._local_keys()
        if not self.signed_in():
            self._show(local, [])
            return

        def done(result: CommandResult) -> None:
            if not result.ok:
                self.main.failed(result)
            self._show(local, results(lookup(result.data, "keys")) if result.ok else [])

        self.main.view(market_views.KEYS, busy="loading keys", done=done, fresh=fresh)

    def _local_keys(self) -> dict[str, str]:
        """key id -> secret key file, for the key files known here."""
        found = {}
        for path in self.session.key_files():
            try:
                key_id = read_secret_key(Path(os.path.expanduser(path))).public_key.display_id
            except (UsageError, OSError):
                continue
            found.setdefault(key_id, path)
        return found

    def _show(self, local: dict[str, str], registered: Sequence[dict[str, Any]]) -> None:
        rows = []
        seen = set()
        for key in registered:
            key_id = cell(key.get("key_id"))
            seen.add(key_id)
            state = key.get("state")
            rows.append(
                Row(
                    key_id,
                    (
                        cell(key.get("label")),
                        cell(key.get("purpose")),
                        cell(state),
                        key_id,
                        cell(local.get(key_id, "")),
                    ),
                    mark=FAILED if state == "revoked" else OK,
                    data={**key, "file": local.get(key_id)},
                )
            )
        for key_id, path in local.items():
            if key_id not in seen:
                rows.append(
                    Row(
                        key_id,
                        ("-", "-", "not registered", key_id, cell(path)),
                        mark=NONE,
                        data={"file": path, "key_id": key_id},
                    )
                )
        assert self.revoked is not None
        self.revoked.set_rows(rows)
        self.refresh_bindings_soon()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.refresh_bindings_soon()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        row = self._row()
        if row is None or not self.signed_in():
            return
        pane = self.query_one("#key-uploads", TextPane)
        self.uploads = True
        self.query_one(Table).display = False
        pane.display = True
        pane.show("loading...", style=DIM)
        pane.focus()
        self.refresh_bindings_soon()

        def done(result: CommandResult) -> None:
            current = self._row()
            if self.uploads and current is not None and current.key == row.key:
                pane.show(result_lines(result))

        if not self.main.read(
            ["market", "dev", "keys", "uploads", row.key], busy="loading uploads", done=done
        ):
            self.not_loaded(pane)

    def title(self) -> str:
        row = self._row()
        return (
            f"Keys{CRUMB}{row.key}{CRUMB}uploads" if self.uploads and row is not None else self.NAME
        )

    def action_back(self) -> None:
        self.back()

    def back(self) -> bool:
        if not self.uploads:
            return False
        self.uploads = False
        self.query_one("#key-uploads").display = False
        self.query_one(Table).display = True
        self.query_one(Table).rows.focus()
        self.refresh_bindings_soon()
        return True

    def action_new(self) -> None:
        def make(prefix: str) -> None:
            prefix = os.path.expanduser(prefix.strip())

            def done(result: CommandResult) -> None:
                if not result.ok:
                    self.main.failed(result)
                    return
                path = cell(lookup(result.data, "secret_key_path"))
                self.session.state.remember_key_file(path)
                self.session.remember({"key": path})
                self.main.say(
                    f"✓ made {path}: keep it outside the plugin folder; r registers it", GREEN
                )
                self.reload()

            self.main.run(["keygen", "--out", prefix], busy="making a key", done=done)

        self.main.ask(
            "New signing key",
            "Where to write it: a path without an extension (.key and .pub are added):",
            make,
            value=self.session.key_prefix(),
            complete=paths,
        )

    def action_register(self) -> None:
        row = self._row()
        if row is None:
            return
        argument = self.session.catalog.get("market dev keys register").argument("purpose")
        purposes = list(argument.choices or ()) if argument is not None else []
        help_of = {
            "production": "signs the builds you publish",
            "development": "signs test builds only",
        }

        def register(values: dict[str, Any]) -> None:
            command = [
                "market",
                "dev",
                "keys",
                "register",
                "--key",
                row.data["file"],
                "--purpose",
                values["purpose"],
                "--label",
                values["label"].strip(),
            ]

            def done(result: CommandResult) -> None:
                if not result.ok:
                    self.main.failed(result)
                    return
                self.main.say(f"✓ registered {row.key}", GREEN)
                self.reload()

            self.main.run(command, busy="registering the key", done=done, view=market_views.KEYS)

        self.main.popup(
            f"Register key {row.key}",
            [
                Pick(
                    "purpose",
                    "What the key signs:",
                    [Choice(purpose, help_of.get(purpose, "")) for purpose in purposes],
                    default="production",
                ),
                Ask("label", "A label to know the key by:", value=_machine_name()),
            ],
            register,
            expect=2,
        )

    def action_revoke(self) -> None:
        row = self._row()
        if row is None:
            return
        identifier = cell(row.data.get("id") or row.key)

        def revoked(result: CommandResult) -> None:
            if result.ok:
                self.main.say(f"✓ revoked {row.key}", GREEN)
                if self.revoked is not None and not self.revoked.showing:
                    self.revoked.drop(row.key)
            else:
                self.main.failed(result)
            self.reload()

        self.main.confirm(
            "Revoke a signing key",
            f"Revoke key {row.key} ({cell(row.data.get('label'))})?",
            lambda: self.main.run(
                ["market", "dev", "keys", "revoke", identifier],
                busy="revoking the key",
                done=revoked,
                view=market_views.KEYS,
            ),
            consequence="The market refuses every build it signs from now on. "
            "This cannot be undone.",
            destructive=True,
        )


# --- Account ------------------------------------------------------------------------------------

ACCOUNT_TABS = ("Profile", "Two-factor", "Sessions", "Pending", "Tokens")
LISTED_ACCOUNT_TABS = ("Sessions", "Pending", "Tokens")


class AccountView(MarketView):
    NAME = "Account"
    BINDINGS = [
        Binding("right_square_bracket", "tab(1)", "tabs", key_display="← → [ ]"),
        Binding("left_square_bracket", "tab(-1)", "tabs", show=False),
        Binding("e", "name", "display name"),
        Binding("P", "password", "password"),
        Binding("e", "two_factor_on", "enable"),
        Binding("d", "two_factor_off", "disable"),
        Binding("x", "end_session", "end session"),
        Binding("a", "approve", "approve"),
        Binding("r", "reject", "reject"),
        Binding("c", "cancel", "cancel"),
        Binding("n", "create_token", "new CI token"),
        Binding("x", "revoke_token", "revoke"),
        Binding("R", "show_revoked", "show revoked"),
        Binding("O", "sign_out", "sign out"),
    ]

    def __init__(self, main: "MainScreen"):
        super().__init__(main)
        self._two_factor_enabled: bool | None = None
        self.revoked: RevokedRows | None = None

    def compose(self) -> ComposeResult:
        yield Tabs(ACCOUNT_TABS, id="account-tabs")
        yield TextPane(id="account-text")
        yield Table([], id="account-rows")

    def on_mount(self) -> None:
        self.revoked = RevokedRows(
            self.query_one("#account-rows", Table), revoked_or_expired_token, "revoked/expired"
        )
        self._layout()

    def binding_description(self, action: str) -> str | None:
        if action == "show_revoked" and self.revoked is not None:
            return self.revoked.description()
        return None

    def action_show_revoked(self) -> None:
        if self.revoked is not None:
            self.revoked.toggle()
            self.refresh_bindings_soon()

    def _tab(self) -> str:
        return self.query_one("#account-tabs", Tabs).current

    def has_tabs(self) -> bool:
        return True

    def _layout(self) -> None:
        listed = self._tab() in ("Sessions", "Pending", "Tokens")
        self.query_one("#account-text").display = not listed
        self.query_one("#account-rows").display = listed
        if self.main.work_has_focus():
            self.focus_target().focus()

    def title(self) -> str:
        return f"Account{CRUMB}{self._tab()}"

    def focus_target(self) -> Widget:
        if self._tab() in ("Sessions", "Pending", "Tokens"):
            return self.query_one("#account-rows", Table).rows
        return self.query_one("#account-text", TextPane)

    def filter_target(self) -> Table | None:
        return (
            self.query_one("#account-rows", Table)
            if self.query_one("#account-rows").display
            else None
        )

    def _row(self) -> Row | None:
        return self.query_one("#account-rows", Table).current

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if not self.is_mounted:
            return True
        tab = self._tab()
        row = self._row()
        data = row.data if row is not None else {}
        rules = {
            "name": tab == "Profile",
            "password": tab == "Profile",
            "two_factor_on": tab == "Two-factor" and self._two_factor() is False,
            "two_factor_off": tab == "Two-factor" and self._two_factor() is True,
            "end_session": tab == "Sessions" and row is not None,
            "approve": tab == "Pending" and data.get("status") == "pending",
            "reject": tab == "Pending" and data.get("status") == "pending",
            "cancel": tab == "Pending" and data.get("status") == "pending",
            "create_token": tab == "Tokens",
            "revoke_token": tab == "Tokens"
            and row is not None
            and not revoked_or_expired_token(data),
            "show_revoked": tab == "Tokens"
            and self.revoked is not None
            and (self.revoked.showing or self.revoked.hidden_count > 0),
        }
        if action == "tab":
            return self.has_tabs()
        if not self.signed_in():
            return False
        return rules.get(action, True)

    def _two_factor(self) -> bool | None:
        return self._two_factor_enabled

    def hidden(self) -> None:
        if self.revoked is not None:
            self.revoked.reset(draw=self._tab() == "Tokens")

    def account_changed(self) -> None:
        super().account_changed()
        self._two_factor_enabled = None

    def action_tab(self, by: int) -> None:
        if self.revoked is not None:
            self.revoked.reset(draw=False)
        self.query_one("#account-tabs", Tabs).step(by)
        self._layout()
        self.refresh_bindings_soon()
        self.reload()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.refresh_bindings_soon()

    def reload(self, fresh: bool = False) -> None:
        text = self.query_one("#account-text", TextPane)
        table = self.query_one("#account-rows", Table)
        if not self.signed_in():
            text.show("not signed in — press S to sign in", style=DIM)
            self.not_signed_in(table)
            return

        def done(result: CommandResult) -> None:
            self._draw(result)

        if not self.main.view(
            market_views.ACCOUNT, busy="loading the account", done=done, fresh=fresh
        ):
            if self._tab() in LISTED_ACCOUNT_TABS:
                table.set_rows([])
                table.set_empty("not loaded: another command is running; ctrl+r loads it")
            else:
                self.not_loaded(text)

    def _draw(self, result: CommandResult) -> None:
        """Draw the tab shown from the account's one view."""
        text = self.query_one("#account-text", TextPane)
        table = self.query_one("#account-rows", Table)
        tab = self._tab()
        if not result.ok:
            text.show(result_lines(result))
            table.set_rows([])
            table.set_empty(presenting.failure_lines(result)[0])
            self.main.failed(result)
            return
        view = result.data if isinstance(result.data, dict) else {}
        enabled = lookup(view, "two_factor.enabled")
        self._two_factor_enabled = enabled if isinstance(enabled, bool) else None
        if tab == "Profile":
            text.show(part_lines(view, "profile"))
        elif tab == "Two-factor":
            text.show(part_lines(view, "two_factor"))
        elif tab == "Sessions":
            self._rows(
                view,
                "sessions",
                ["LABEL", "CREATED", "LAST SEEN", "EXPIRES", "ID"],
                lambda row: (
                    cell(row.get("label")) + (" (this one)" if row.get("current") else ""),
                    when(row.get("created_at")),
                    when(row.get("last_seen_at")),
                    when(row.get("expires_at")),
                    cell(row.get("id")),
                ),
            )
        elif tab == "Pending":
            self._rows(
                view,
                "pending_actions",
                ["STATUS", "SUMMARY", "TOKEN", "EXPIRES", "ID"],
                lambda row: (
                    cell(row.get("status")),
                    cell(row.get("summary")),
                    cell(lookup(row, "token.label")),
                    when(row.get("expires_at")),
                    cell(row.get("id")),
                ),
            )
        else:
            self._rows(
                view,
                "tokens",
                ["LABEL", "SCOPES", "EXPIRES", "LAST USED", "ID"],
                lambda row: (
                    cell(row.get("label")),
                    ", ".join(cell(scope) for scope in row.get("scopes") or []),
                    when(row.get("expires_at")),
                    when(row.get("last_used_at")),
                    cell(row.get("id")),
                ),
            )
        self.refresh_bindings_soon()

    def _tokens(self) -> list[str]:
        account = self.session.account
        return ["market", "admin" if account is not None and account.is_admin else "dev", "tokens"]

    def _rows(
        self,
        view: dict[str, Any],
        part: str,
        headers: list[str],
        cells: Callable[[dict[str, Any]], tuple[str, ...]],
    ) -> None:
        table = self.query_one("#account-rows", Table)
        table.set_headers(headers)
        if part not in view:
            table.set_rows([])
            table.set_empty("not readable with this credential")
            return
        table.set_empty("(none)")
        rows = [Row(cell(row.get("id")), cells(row), data=row) for row in results(view[part])]
        if part == "tokens" and self.revoked is not None:
            self.revoked.set_rows(rows)
        else:
            table.set_rows(rows)

    def _act(self, command: list[str], busy: str, what: str) -> None:
        """One request, answered with the account's view, which the tab is drawn from."""

        def done(result: CommandResult) -> None:
            if not result.ok:
                self.main.failed(result)
            else:
                self.main.say(presenting.pending_action_line(result.data) or f"✓ {what}", GREEN)
            self.reload()

        self.main.run(command, busy=busy, done=done, view=market_views.ACCOUNT)

    def action_name(self) -> None:
        self.main.ask(
            "Display name",
            "The name the market shows for you:",
            lambda name: self._act(
                ["market", "account", "name", "set", name.strip()],
                "renaming",
                "display name changed",
            ),
        )

    def action_password(self) -> None:
        # The command asks the current password and the new one twice, as steps of the popup.
        self.main.popup(
            "Change the password",
            [],
            lambda _values: self._act(
                ["market", "account", "password"], "changing the password", "password changed"
            ),
            expect=3,
        )

    def action_two_factor_on(self) -> None:
        # The command shows the new secret, asks a code and the password, then shows the
        # recovery codes: all in the popup.
        self.main.popup(
            "Turn two-factor sign-in on",
            [],
            lambda _values: self._act(
                ["market", "account", "two-factor", "enable"],
                "turning two-factor on",
                "two-factor sign-in is on",
            ),
            expect=4,
        )

    def action_two_factor_off(self) -> None:
        self.main.confirm(
            "Turn two-factor sign-in off",
            "Turn two-factor sign-in off for your account?",
            lambda: self._act(
                ["market", "account", "two-factor", "disable"],
                "turning two-factor off",
                "two-factor sign-in is off",
            ),
            consequence="Signing in then needs your password only, and decisions that need a "
            "code are refused.",
            destructive=True,
            expect=2,
        )

    def action_end_session(self) -> None:
        row = self._row()
        if row is not None:
            self.main.confirm(
                "End a session",
                f"End session {row.cells[0]}?",
                lambda: self._act(
                    ["market", "account", "sessions", "end", row.key],
                    "ending the session",
                    "session ended",
                ),
                consequence="The CLI signed in with it must sign in again.",
                destructive=True,
            )

    def action_approve(self) -> None:
        row = self._row()
        if row is not None:
            self.main.confirm(
                "Approve a pending action",
                f"Approve: {row.cells[1]}?",
                lambda: self._act(
                    ["market", "account", "pending", "approve", row.key], "approving", "approved"
                ),
                consequence=f"It runs as you, asked by the token {row.cells[2]}.",
                expect=2,
            )

    def action_reject(self) -> None:
        row = self._row()
        if row is not None:
            self.main.confirm(
                "Reject a pending action",
                f"Reject: {row.cells[1]}?",
                lambda: self._act(
                    ["market", "account", "pending", "reject", row.key], "rejecting", "rejected"
                ),
                consequence="It does not run; the token that asked is told.",
            )

    def action_cancel(self) -> None:
        row = self._row()
        if row is not None:
            self.main.confirm(
                "Cancel a pending action",
                f"Cancel: {row.cells[1]}?",
                lambda: self._act(
                    ["market", "account", "pending", "cancel", row.key], "cancelling", "cancelled"
                ),
                consequence="It does not run.",
            )

    def action_create_token(self) -> None:
        command = self._tokens()
        argument = self.session.catalog.get(
            "market admin tokens create" if command[1] == "admin" else "market dev tokens create"
        ).argument("scopes")
        scopes = list(argument.choices or ()) if argument is not None else []

        def create(values: dict[str, Any]) -> None:
            words = [*command, "create", "--label", values["label"].strip()]
            for scope in values["scopes"]:
                words += ["--scope", scope]
            if values["days"].strip():
                words += ["--days", values["days"].strip()]
            self.main.run(
                words,
                busy="creating the token",
                done=self._token_created,
                view=market_views.ACCOUNT,
            )

        self.main.popup(
            "New CI token",
            [
                Ask("label", "A label to know the token by (where it is used):"),
                PickMany(
                    "scopes",
                    "What the token may do:",
                    [Choice(scope, scope_help(scope)) for scope in scopes],
                ),
                Ask(
                    "days",
                    "Days it lasts (empty: the market's default):",
                    optional=True,
                ),
            ],
            create,
            expect=2,
        )

    def _token_created(self, result: CommandResult) -> None:
        if not result.ok:
            self.main.failed(result)
            return
        token = lookup(result.data, "token")
        self.main.say("✓ token created", GREEN)
        self.reload()
        self.main.show_once(
            "New CI token",
            "Your CI token; store it as a secret of your CI:",
            plain(cell(token), style=f"bold {GREEN}"),
        )

    def action_revoke_token(self) -> None:
        row = self._row()
        if row is None:
            return

        def revoked(result: CommandResult) -> None:
            if not result.ok:
                self.main.failed(result)
            else:
                self.main.say("✓ token revoked", GREEN)
                if self.revoked is not None and not self.revoked.showing:
                    self.revoked.drop(row.key)
            self.reload()

        self.main.confirm(
            "Revoke a CI token",
            f"Revoke token {row.cells[0]}?",
            lambda: self.main.run(
                [*self._tokens(), "revoke", row.key],
                busy="revoking the token",
                done=revoked,
                view=market_views.ACCOUNT,
            ),
            consequence="Whatever uses it stops working at once. This cannot be undone.",
            destructive=True,
        )

    def action_sign_out(self) -> None:
        account = self.session.account
        who = f"{cell(account.email)} at {cell(account.market)}" if account else "this account"
        self.main.confirm(
            "Sign out",
            f"Sign out {who}?",
            self.main.sign_out,
            consequence="The session ends and is forgotten here; other kept accounts stay.",
        )


# --- Review -------------------------------------------------------------------------------------


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def shown_submission(release: Any) -> int | None:
    """The number of the submission in a release read with `releases show`; None for a release
    with none (from a repository, or a market older than numbered submissions)."""
    return _number(lookup(release, "submission.number"))


WHAT_SHIPS = "What ships"
REVIEW_TABS = (WHAT_SHIPS, *RELEASE_TABS)
"""A release's details for a reviewer: what an approval publishes first, then the build's."""

PAGE_FIELDS = (
    ("summary", "summary"),
    ("description", "description"),
    ("categories", "categories"),
    ("tags", "tags"),
    ("homepage", "homepage"),
    ("support", "support_url"),
    ("privacy", "privacy_policy_url"),
    ("data disclosure", "data_disclosure"),
    ("icon", "icon"),
    ("screenshots", "screenshots"),
)
"""A Store page's fields, as a reviewer reads them, and their keys in the market's content."""
IMAGE_FIELDS = frozenset({"icon", "screenshots"})
LONG_FIELDS = frozenset(
    {"description", "data_disclosure", "homepage", "support_url", "privacy_policy_url"}
)
"""Page fields shown in full, line breaks kept, never cut: what is approved is read whole."""
DIFF_CONTEXT_LINES = 2
FIELD_WIDTH = 17


def _field_value(key: str, value: Any) -> str:
    """A page field's value as plain text; images by their ids, which a terminal cannot show."""
    if key == "icon":
        return f"image {cell(value)}" if value else "none"
    if key == "screenshots":
        shots = value if isinstance(value, list) else []
        if not shots:
            return "none"
        return "\n".join(
            f"image {cell(lookup(shot, 'media'))}"
            + (f" “{cell(lookup(shot, 'caption'))}”" if lookup(shot, "caption") else "")
            for shot in shots
        )
    if key in LONG_FIELDS:
        return shown_text(value) if isinstance(value, str) and value else "none"
    if isinstance(value, list):
        return ", ".join(cell(item) for item in value) or "none"
    return cell(value) if value not in (None, "") else "none"


def _diff(before: str, after: str) -> Text:
    """A changed long field as a line diff, a few lines of context around each change, so a
    change deep in the text shows: `-` the published line, `+` the submitted one."""
    text = Text()
    lines = difflib.unified_diff(
        before.splitlines(), after.splitlines(), lineterm="", n=DIFF_CONTEXT_LINES
    )
    for line in list(lines)[2:]:  # past the `---` and `+++` file lines
        if line.startswith("@@"):
            text.append("  …\n", style=DIM)
        elif line.startswith("-"):
            text.append(f"  - {line[1:]}\n", style=RED)
        elif line.startswith("+"):
            text.append(f"  + {line[1:]}\n", style=GREEN)
        else:
            text.append(f"    {line[1:]}\n", style=BODY)
    return text


def _indented(value: str) -> str:
    return "\n".join("  " + line for line in value.splitlines() or [""])


def what_ships_text(release: Any) -> Text:
    """What an approval of `release` publishes, from `releases show`: its version and What's new,
    and the Store page change that goes with it, field by field (published against submitted)."""
    text = Text()
    if not isinstance(release, dict) or not {"page", "whats_new", "version_name"} & release.keys():
        text.append(
            "this market does not say what an approval ships: check it in the console\n",
            style=ORANGE,
        )
        return text
    text.append("version".ljust(FIELD_WIDTH), style=DIM)
    text.append(f"{cell(release.get('version_name') or release.get('version'))}\n", style=BODY)
    whats_new = release.get("whats_new")
    if isinstance(whats_new, str) and whats_new.strip():
        text.append("What's new\n", style=DIM)
        text.append(_indented(shown_text(whats_new)) + "\n", style=BODY)
    else:
        text.append("no What's new\n", style=BODY)
    text.append("\n")
    page = release.get("page")
    if not isinstance(page, dict):
        text.append("no Store page changes go with this release\n", style=BODY)
        return text
    submitted = page.get("content") if isinstance(page.get("content"), dict) else {}
    published = page.get("published_content")
    first = not isinstance(published, dict)
    text.append(
        f"Store page #{cell(page.get('number'))}"
        + (": a first page, every field\n" if first else ": against the published page\n"),
        style=BODY,
    )
    images_changed: list[str] = []
    for label, key in PAGE_FIELDS:
        value = _field_value(key, submitted.get(key))
        text.append(label.ljust(FIELD_WIDTH), style=DIM)
        if first:
            changed = submitted.get(key) not in (None, "", [])
            text.append(
                (value if "\n" not in value else "\n" + _indented(value)) + "\n", style=BODY
            )
        else:
            before = _field_value(key, published.get(key))
            changed = published.get(key) != submitted.get(key)
            if not changed:
                text.append("unchanged\n", style=DIM)
                continue
            text.append("changed\n", style=ORANGE)
            if key in LONG_FIELDS:
                text.append_text(_diff(before, value))
                continue
            text.append("  published\n", style=DIM)
            text.append(_indented(_indented(before)) + "\n", style=BODY)
            text.append("  submitted\n", style=DIM)
            text.append(_indented(_indented(value)) + "\n", style=BODY)
        if changed and key in IMAGE_FIELDS:
            images_changed.append(label)
    if images_changed:
        text.append(
            f"\ncheck images in the console: the {' and '.join(images_changed)} changed, "
            "and a terminal cannot show them\n",
            style=ORANGE,
        )
    return text


def approval_covers(row: Row, release: Any) -> str:
    """What `a` approves, as the details showed it: the build, its What's new, and the Store
    page change that goes with it."""
    covers = f"Approves build {row.key} of {row.cells[0]} {row.cells[1]} and its What's new"
    number = lookup(release, "page.number")
    if number is not None:
        covers += f", and Store page #{cell(number)}"
    return covers + "."


def submission_line(release: Any) -> str:
    """The submission a reviewer decides, at the top of the release's details."""
    number = shown_submission(release)
    if number is None:
        return "no submission: a release from a repository"
    return f"submission #{number}, submitted {when(lookup(release, 'submission.submitted_at'))}"


class ReviewView(MarketView):
    NAME = "Review"
    BINDINGS = [
        Binding("right_square_bracket", "tab(1)", "tabs", key_display="← → [ ]"),
        Binding("left_square_bracket", "tab(-1)", "tabs", show=False),
        Binding("a", "approve", "approve"),
        Binding("r", "reject", "reject"),
        Binding("d", "download", "download"),
        Binding("escape", "back", "back"),
    ]

    def __init__(self, main: "MainScreen"):
        super().__init__(main)
        self.release: Row | None = None
        self.read_release: dict[str, Any] | None = None
        """The release, as its view (`/views/review/<id>`) showed it, at the details' top: a
        decision names its submission, never the queue's, which may be older. A submission
        changed since is refused by the market (`submission_changed`), never decided."""

    def compose(self) -> ComposeResult:
        yield Table(
            ["PLUGIN", "VERSION", "STATE", "UPDATED", "REVIEW", "RELEASE ID"],
            id="queue",
            empty="nothing waits for review",
        )
        with Vertical(id="release"):
            yield Tabs(REVIEW_TABS, id="review-tabs")
            yield TextPane(id="review-text")

    def on_mount(self) -> None:
        self.query_one("#release").display = False

    def enter_hint(self) -> str | None:
        return "details" if self.release is None else None

    def title(self) -> str:
        if self.release is None:
            return f"Review{CRUMB}queue"
        return f"Review{CRUMB}{self.release.cells[0]} {self.release.cells[1]}{CRUMB}{self.query_one('#review-tabs', Tabs).current}"

    def focus_target(self) -> Widget:
        return (
            self.query_one("#review-text")
            if self.release is not None
            else self.query_one("#queue", Table).rows
        )

    def _selected(self) -> Row | None:
        return self.release or self.query_one("#queue", Table).current

    def has_tabs(self) -> bool:
        return self.release is not None

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if not self.is_mounted:
            return True
        rules = {
            "tab": self.has_tabs(),
            "back": self.release is not None,
            "approve": self._selected() is not None,
            "reject": self._selected() is not None,
            "download": self._selected() is not None,
        }
        return rules.get(action, True) and self.signed_in()

    def reload(self, fresh: bool = False) -> None:
        table = self.query_one("#queue", Table)
        if not self.signed_in():
            self.not_signed_in(table)
            return
        if self.release is not None:
            self._load_release(self.release, fresh=fresh)
            return

        def done(result: CommandResult) -> None:
            if not result.ok:
                table.set_rows([])
                table.set_empty(presenting.failure_lines(result)[0])
                self.main.failed(result)
                return
            table.set_rows(
                [
                    Row(
                        cell(row.get("id")),
                        (
                            cell(row.get("plugin_id")),
                            cell(row.get("version")),
                            cell(row.get("state")),
                            when(row.get("updated_at")),
                            ", ".join(cell(reason) for reason in row.get("review_reasons") or []),
                            cell(row.get("id")),
                        ),
                        data=row,
                    )
                    for row in results(lookup(result.data, "releases"))
                ]
            )
            self.refresh_bindings_soon()

        self.main.view(market_views.REVIEW, busy="loading the queue", done=done, fresh=fresh)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        row = self.query_one("#queue", Table).current
        if row is None:
            return
        self.release = row
        self.read_release = None
        self.query_one("#review-tabs", Tabs).show_tab(WHAT_SHIPS)
        self.query_one("#queue").display = False
        self.query_one("#release").display = True
        self.query_one("#review-text").focus()
        self.refresh_bindings_soon()
        self._load_release(row)

    def _load_release(self, release: Row, *, fresh: bool = False) -> None:
        """The release's view, then its tab: a reviewer reads what a decision names."""
        pane = self.query_one("#review-text", TextPane)

        def done(result: CommandResult) -> None:
            if self.release is not release:
                return
            if not result.ok:
                pane.show(result_lines(result))
                self.main.failed(result)
                return
            read = lookup(result.data, "release")
            self.read_release = read if isinstance(read, dict) else {}
            self._load_tab(fresh=fresh)

        pane.show("loading...", style=DIM)
        path = market_views.release_view(release.key)
        if not self.main.view(path, busy="loading the release", done=done, fresh=fresh):
            self.not_loaded(pane)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.refresh_bindings_soon()

    def action_tab(self, by: int) -> None:
        self.query_one("#review-tabs", Tabs).step(by)
        self.refresh_bindings_soon()
        self._load_tab()

    def _load_tab(self, *, fresh: bool = False) -> None:
        release = self.release
        assert release is not None
        if self.read_release is None:
            return  # the release is read first; its tab follows
        tabs = self.query_one("#review-tabs", Tabs)
        tab = tabs.current
        pane = self.query_one("#review-text", TextPane)
        header = submission_line(self.read_release)
        if tab == WHAT_SHIPS:  # from the release read when it opened: nothing more to read
            pane.show(Text.assemble(header, "\n\n", what_ships_text(self.read_release)))
            return

        def done(result: CommandResult) -> None:
            if self.release is release and tabs.current == tab:
                pane.show(Text.assemble(header, "\n\n", result_lines(result)))

        pane.show("loading...", style=DIM)
        command = ["market", "admin", "releases", tab.lower(), release.key]
        if not self.main.read(command, busy=f"loading {tab.lower()}", done=done, fresh=fresh):
            self.not_loaded(pane)

    def action_back(self) -> None:
        self.back()

    def back(self) -> bool:
        if self.release is None:
            return False
        self.release = None
        self.read_release = None
        self.query_one("#release").display = False
        self.query_one("#queue").display = True
        self.query_one("#queue", Table).rows.focus()
        self.refresh_bindings_soon()
        return True

    def _decided(self, what: str) -> Callable[[CommandResult], None]:
        """After a decision: back to the queue, drawn from the view the decision answered with
        (a refusal for `submission_changed` brings the fresh queue too)."""

        def done(result: CommandResult) -> None:
            if not result.ok:
                self.main.failed(result)
                if result.code == "submission_changed":
                    self.main.say(
                        "it was submitted again since the queue was read: shown again, read it "
                        "again before deciding",
                        RED,
                    )
                    self.back()
                    self.reload()
                return
            self.main.say(presenting.pending_action_line(result.data) or f"✓ {what}", GREEN)
            self.back()
            self.reload()

        return done

    def _submission(self) -> list[str] | None:
        """`--submission <n>` of the release shown (nothing for one without a submission), or
        None, said why, when there is nothing to decide on: the details not read yet, or a queue
        that showed another submission than the release read since (both are read again)."""
        if self.release is None or self.read_release is None:
            self.main.say("open the release first: enter reads it", RED)
            return None
        shown = shown_submission(self.read_release)
        queued = _number(lookup(self.release.data, "submission_number"))
        if queued is not None and queued != shown:
            self.main.say(
                f"it was submitted again since the queue was read (#{queued}, now "
                f"#{cell(shown)}): reloaded, read it again before deciding",
                RED,
            )
            self.back()
            # The queue is read again, not taken from what is kept.
            self.main.expire_views(market_views.REVIEW)
            with self.main.keeping_message():
                self.reload()
            return None
        return [] if shown is None else ["--submission", str(shown)]

    def action_approve(self) -> None:
        row = self._selected()
        submission = self._submission() if row is not None else None
        if row is not None and submission is not None:
            self.main.confirm(
                "Approve a release",
                f"Approve {row.cells[0]} {row.cells[1]}?",
                lambda: self.main.run(
                    ["market", "admin", "releases", "approve", row.key, *submission],
                    busy="approving",
                    done=self._decided(f"{row.cells[0]} {row.cells[1]} approved"),
                    view=market_views.REVIEW,
                ),
                consequence=f"{approval_covers(row, self.read_release)} It is published: every "
                "EpicStaff that uses this market can install it.",
                expect=2,
            )

    def action_reject(self) -> None:
        row = self._selected()
        submission = self._submission() if row is not None else None
        if row is not None and submission is not None:
            self.main.ask(
                "Reject a release",
                f"Reject {row.cells[0]} {row.cells[1]}. The reason its developer reads:",
                lambda reason: self.main.run(
                    [
                        "market",
                        "admin",
                        "releases",
                        "reject",
                        row.key,
                        "--reason",
                        reason,
                        *submission,
                    ],
                    busy="rejecting",
                    done=self._decided(f"{row.cells[0]} {row.cells[1]} rejected"),
                    view=market_views.REVIEW,
                ),
                expect=2,
            )

    def action_download(self) -> None:
        row = self._selected()
        if row is not None:
            default = str(Path.cwd() / f"{row.cells[0]}-{row.cells[1]}.esplugin")

            def download(path: str) -> None:
                self.main.run(
                    [
                        "market",
                        "admin",
                        "releases",
                        "download",
                        row.key,
                        "--out",
                        os.path.expanduser(path.strip()),
                    ],
                    busy="downloading",
                    done=lambda result: (
                        self.main.failed(result)
                        if not result.ok
                        else self.main.say(f"✓ saved {cell(path)}", GREEN)
                    ),
                )

            self.main.ask(
                "Download a release",
                "Save the package as:",
                download,
                value=default,
                complete=paths,
            )


def _machine_name() -> str:
    try:
        return os.uname().nodename.split(".")[0] or "this computer"
    except AttributeError:
        return os.environ.get("COMPUTERNAME", "this computer")


class EditorError(Exception):
    """The editor could not run, or what it saved cannot be read: nothing is saved."""


def edit_in_editor(text: str, suffix: str) -> str:
    """Open `text` in `$VISUAL` / `$EDITOR` (vi by default) and return what it saved. The
    temporary file is removed on every path.

    Raises:
        EditorError: Why there is nothing to save, in words for the person.
    """
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    try:
        command = shlex.split(editor)
    except ValueError as error:
        raise EditorError(f"cannot read the editor command {editor!r}: {error}") from None
    if not command:
        raise EditorError("$EDITOR is empty: set it to your editor")
    try:
        handle, name = tempfile.mkstemp(suffix=suffix, prefix="epicstaff-edit-")
    except OSError as error:
        raise EditorError(f"cannot make a file to edit: {error}") from None
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        try:
            completed = subprocess.run([*command, name], check=False)
        except FileNotFoundError:
            raise EditorError(f"no editor {command[0]!r}: set $EDITOR to your editor") from None
        if completed.returncode != 0:
            raise EditorError(f"{command[0]} exited with {completed.returncode}")
        try:
            return Path(name).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise EditorError("the edited text is not UTF-8") from None
    except OSError as error:
        raise EditorError(f"cannot run the editor: {error}") from None
    finally:
        Path(name).unlink(missing_ok=True)
