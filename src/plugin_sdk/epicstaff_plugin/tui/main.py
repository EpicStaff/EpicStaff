"""The main screen: a one-line header, a menu pane and a work pane side by side (lazygit style),
an optional log strip and the key bar, which also shows the last message. Every question is asked
in a popup over the panes (`popup`).

The menu lists things (Folder, Plugins, Keys, Account, and Review for an administrator); the work
pane shows the selected one (`views`). Everything is done with keys: the key bar lists the ones
that work where the focus is, `?` shows them all.
"""

import contextlib
import shlex
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from typing import Any, TypeVar

from rich.text import Text
from textual import events
from textual.app import ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import OptionList, RichLog, Static
from textual.widgets.option_list import Option

from epicstaff_plugin.cli.human import shown_text
from epicstaff_plugin.cli.invoke import CommandResult
from epicstaff_plugin.cli.market_service import tls
from epicstaff_plugin.cli.market_service.client import retry_after_seconds
from epicstaff_plugin.cli.market_service.profiles import (
    TOKEN_ENVIRONMENT_VARIABLE,
    CredentialsError,
)
from epicstaff_plugin.tui import presenting
from epicstaff_plugin.tui.engine import still_checked
from epicstaff_plugin.tui.popup import Ask, Confirm, Popup, Show, Step, Values
from epicstaff_plugin.tui.screens import BASE_CSS, StartScreen, too_small
from epicstaff_plugin.tui.session import FROM_ENVIRONMENT, Account, Session, account_of
from epicstaff_plugin.tui.views import (
    KEPT_SECONDS,
    AccountView,
    EditorError,
    FolderView,
    KeysView,
    PluginsView,
    ReviewView,
    View,
    edit_in_editor,
    result_lines,
    when,
)
from epicstaff_plugin.tui.widgets import (
    ACCENT,
    BACKGROUND,
    BODY,
    BORDER,
    DIM,
    NONE,
    OK,
    ORANGE,
    RED,
    SPINNER,
    KeyBar,
    Row,
    RowList,
    Table,
    TextPane,
    plain,
)

Outcome = TypeVar("Outcome")
VIEWS: tuple[type[View], ...] = (FolderView, PluginsView, KeysView, AccountView, ReviewView)
DROPPED_WORDS = frozenset({"--json", "--no-input"})
SPIN_SECONDS = 0.12
NEW_ACCOUNT = "+new"
"""The accounts row that signs in to an account not kept yet."""

TOO_MANY_REQUESTS = "too_many_requests"
WHOAMI = ("market", "whoami")


def retry_wait(result: CommandResult) -> int | None:
    """The seconds a market that refused for too many requests asks to wait, or None."""
    error = result.error or {}
    if result.ok or error.get("code") != TOO_MANY_REQUESTS:
        return None
    return retry_after_seconds(error.get("retry_after"))


LOG_LINES = 500
"""How many lines the log strip keeps."""

KEY_MAP = (
    ("Everywhere", ""),
    ("1-5", "jump to a menu item"),
    ("tab / S-tab, h / l", "move between the menu and the work pane"),
    ("↑ ↓, j / k", "move"),
    ("enter", "open, drill in"),
    ("esc", "back, up a level; in a popup, a step back or cancel"),
    ("[ ]", "switch tabs, from the work pane or the menu"),
    ("/", "filter the focused list"),
    ("^r", "refresh (r too in Folder and Plugins)"),
    ("?", "this help"),
    (":", "run any command, Tab completes its words"),
    ("L", "show or hide the log of the last commands"),
    ("S", "your kept sign-ins: switch account or market, or sign in to another"),
    ("q, ^c", "quit"),
    ("Folder", ""),
    ("enter", "work on the selected folder"),
    ("o / n", "open another folder / make a new plugin from the sample"),
    ("v / p / u", "validate / pack (and verify) / upload the last package"),
    ("a / w", "choose the built app and its lock / the SDK wheel; remembered for the folder"),
    ("Plugins", ""),
    ("[ ]", "previous / next tab: Builds │ Listing │ Versions, or a build's tabs"),
    ("Builds", "enter details: each upload of a version, by its number"),
    (
        "Listing",
        (
            "e edit the draft in $EDITOR (it goes with your next version), m add media, "
            "x delete media, d discard"
        ),
    ),
    (
        "Versions",
        (
            "n new (with no unreleased version), b choose its build, e What's new in $EDITOR, "
            "c rename, s submit (with the Store page draft), w withdraw, x delete, D deprecate, "
            "U undeprecate"
        ),
    ),
    ("Keys", ""),
    ("n / r / x", "new key / register it / revoke it; enter lists its uploads"),
    ("R", "show or hide the revoked keys"),
    ("Account", ""),
    ("[ ]", "Profile │ Two-factor │ Sessions │ Pending │ Tokens"),
    ("Profile", "e display name, P password"),
    ("Two-factor", "e enable, d disable"),
    ("Sessions", "x end"),
    ("Pending", "a approve, r reject, c cancel"),
    ("Tokens", "n new CI token (shown once), x revoke, R show or hide revoked and expired"),
    ("O", "sign out of this account (its profile only)"),
    ("Review (administrators)", ""),
    ("enter", "details: [ ] Findings │ Permissions │ Diff │ Files │ Log"),
    ("a / r / d", "approve / reject with a reason / download"),
)


class Menu(RowList):
    """The things the work pane shows; the highlighted one is shown."""


class MainScreen(Screen[None]):
    CSS = (
        BASE_CSS
        + f"""
    #main {{ height: 100%; }}
    #header {{ height: 1; padding: 0 1; }}
    #header-left {{ width: 1fr; }}
    #header-right {{ width: auto; color: {ORANGE}; }}
    #body {{ height: 1fr; }}
    #menu-pane {{ width: 22; border: round {BORDER}; border-title-color: {DIM}; }}
    #work {{ width: 1fr; border: round {BORDER}; border-title-color: {DIM}; }}
    #menu-pane:focus-within, #work:focus-within {{ border: round {ACCENT}; border-title-color: {ACCENT}; }}
    Menu {{ border: none; padding: 0; height: 1fr; background: {BACKGROUND}; }}
    Menu:focus {{ border: none; background-tint: {BACKGROUND} 0%; }}
    Menu > .option-list--option {{ padding: 0 1; color: {BODY}; }}
    Menu > .option-list--option-highlighted {{ background: {BORDER}; color: {BODY}; text-style: none; }}
    Menu:focus > .option-list--option-highlighted {{ background: {ACCENT}; color: #ffffff; text-style: none; }}
    #overlay {{ display: none; }}
    #accounts {{ display: none; }}
    #log {{ height: 8; border-top: solid {BORDER}; background: {BACKGROUND}; color: {DIM}; display: none; padding: 0 1; }}
    """
    )
    BINDINGS = [
        Binding("1", "menu(0)", "jump", key_display="1-5", show=False),
        *(
            Binding(str(number), f"menu({number - 1})", "jump", show=False)
            for number in range(2, 6)
        ),
        Binding("tab", "switch_focus", "pane", show=False),
        Binding("shift+tab", "switch_focus", "pane", show=False),
        Binding("h", "focus_menu", "menu", show=False),
        Binding("l", "focus_work", "work", show=False),
        Binding("escape", "back", "back", show=False),
        Binding("slash", "filter", "filter", key_display="/"),
        Binding("ctrl+r", "reload", "refresh", show=False),
        Binding("question_mark", "help", "help", key_display="?"),
        Binding("colon", "command", "command", key_display=":"),
        Binding("L", "log", "log", show=False),
        Binding("S", "accounts", "accounts", show=False),
        Binding("right_square_bracket", "tab(1)", "tabs", key_display="[ ]"),
        Binding("left_square_bracket", "tab(-1)", "tabs", show=False),
        Binding("q", "quit", "quit"),
        Binding("ctrl+c", "quit", "quit", show=False, priority=True),
    ]

    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self.busy: str | None = None
        self._message_after: Text | None = None
        """The message to show again once the running read ends (`run_work`)."""
        self._in_outcome = False
        """Whether a finished work's `done` runs now: what it starts follows from its outcome."""
        self.watches: set[str] = set()
        self._spin = 0
        self.views: dict[str, View] = {}
        self.current: View | None = None
        self.overlay_open = False
        self.account_generation = 0
        """Moves on when the account changes: the watches begun for the account before end,
        and what they still bring back is dropped. A command cannot be running then: the
        account is not changed while one runs (`refused_while_busy`)."""
        self._command_popup: Popup | None = None
        """The popup whose answers started the running command: the command's own questions
        are added to it, and it closes when the command ends."""
        self._started = 0
        """How many commands began: a popup sees whether its answers started one."""
        self._kept: dict[tuple[str, ...], tuple[float, CommandResult]] = {}
        """What the market answered to a read (`load`), with when, for this account."""
        self._loading: set[tuple[str, ...]] = set()
        """The reads asked now or waiting to be retried: asking one again is dropped."""

    @property
    def closing(self) -> threading.Event:
        """Set when the application quits: background watches end at once."""
        return self.app.closing  # type: ignore[attr-defined]

    # --- layout -------------------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Vertical(id="main"):
            with Horizontal(id="header"):
                yield Static(id="header-left")
                yield Static(id="header-right")
            with Horizontal(id="body"):
                with Vertical(id="menu-pane"):
                    yield Menu(id="menu")
                with Vertical(id="work"):
                    for view_class in VIEWS:
                        view = view_class(self)
                        self.views[view_class.NAME] = view
                        yield view
                    yield TextPane(id="overlay")
                    yield Table(
                        ["MARKET", "EMAIL", "ROLE", "PROFILE", "EXPIRES"],
                        id="accounts",
                        empty="no sign-in is kept here",
                    )
            yield RichLog(id="log", markup=False, wrap=True, max_lines=LOG_LINES)
            yield KeyBar(id="keys")
        yield Static(id="too-small")

    def on_mount(self) -> None:
        self.app.person.attach(self)  # type: ignore[attr-defined]
        self.query_one("#menu-pane").border_title = plain(" Menu ")
        for view in self.views.values():
            view.display = False
        self._fill_menu()
        self._resized(self.app.size.width, self.app.size.height)
        self.set_interval(SPIN_SECONDS, self._tick)
        self._header()
        self._keep_check()
        self.action_focus_work()
        self._resume_watch()

    def on_resize(self, event: events.Resize) -> None:
        self._resized(event.size.width, event.size.height)

    def _resized(self, width: int, height: int) -> None:
        small = too_small(width, height)
        self.query_one("#main").display = not small
        notice = self.query_one("#too-small", Static)
        notice.display = small
        notice.update(plain("enlarge the terminal to at least 80 x 24"))

    def _menu_items(self) -> list[str]:
        account = self.session.account
        names = [view.NAME for view in VIEWS if view is not ReviewView]
        if account is not None and account.is_admin:
            names.append(ReviewView.NAME)
        return names

    def _fill_menu(self) -> None:
        menu = self.query_one(Menu)
        chosen = self.current.NAME if self.current is not None else None
        names = self._menu_items()
        menu.set_options(
            Option(plain(f"{index}  {name}"), id=name) for index, name in enumerate(names, 1)
        )
        menu.highlighted = names.index(chosen) if chosen in names else 0
        self._show(names[menu.highlighted or 0])

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if isinstance(event.option_list, Menu) and event.option.id is not None:
            self._show(str(event.option.id))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if isinstance(event.option_list, Menu):
            self.action_focus_work()
        elif event.option_list is self.query_one("#accounts", Table).rows:
            row = self.query_one("#accounts", Table).current
            if row is not None:
                self._account_chosen(row)

    def _show(self, name: str) -> None:
        view = self.views[name]
        if view is self.current and view.display:
            return
        self._close_overlay()
        if self.current is not None and self.current is not view:
            self.current.hidden()
        for other in self.views.values():
            other.display = other is view
        self.current = view
        view.shown()
        self.retitle()

    def retitle(self) -> None:
        if self.current is None:
            return
        number = (
            self._menu_items().index(self.current.NAME) + 1
            if self.current.NAME in self._menu_items()
            else 0
        )
        if self.overlay_open:
            self.query_one("#work").border_title = plain(f" {self._overlay_title} ")
            return
        self.query_one("#work").border_title = plain(f" [{number}] {self.current.title()} ")

    def _header(self) -> None:
        line = Text("epicstaff-plugin", style=f"bold {ACCENT}")
        line.append(" │ ", style=BORDER)
        account = self.session.account
        if account is None:
            line.append("not signed in — S signs in", style=DIM)
        else:
            line.append(presenting.text(account.market), style=BODY)
            if account.email:
                line.append(f" · {presenting.text(account.email)}", style=BODY)
            if account.role:
                line.append(f" ({presenting.text(account.role)})", style=DIM)
            if account.from_environment:
                line.append(f" · {FROM_ENVIRONMENT}", style=ORANGE)
            elif account.profile:
                line.append(f" · {presenting.text(account.profile)}", style=DIM)
        if tls.insecure():
            # EPICSTAFF_PLUGIN_INSECURE: every market connection of this UI is unchecked.
            line.append(" · TLS CHECKS OFF", style=f"bold {RED}")
        line.append(" │ ", style=BORDER)
        folder = self.session.folder
        if folder is None:
            line.append("no plugin folder", style=DIM)
        else:
            line.append(
                f"{presenting.text(folder.plugin_id)} {presenting.text(folder.version)}", style=BODY
            )
            line.append(f"  {presenting.text(folder.path)}", style=DIM)
        self.query_one("#header-left", Static).update(line)

    def _tick(self) -> None:
        right = self.query_one("#header-right", Static)
        activity = self.busy or (f"watching {len(self.watches)} build(s)" if self.watches else None)
        if activity is None:
            right.update(plain(""))
            return
        self._spin = (self._spin + 1) % len(SPINNER)
        right.update(plain(f" {SPINNER[self._spin]} {activity}", style=ORANGE))

    # --- focus and keys ---------------------------------------------------------------------------

    def work_has_focus(self) -> bool:
        focused = self.app.focused
        return focused is not None and self.query_one("#work") in focused.ancestors_with_self

    def enter_hint(self) -> str | None:
        if not self.is_mounted:
            return None
        if self.query_one(Menu).has_focus:
            return "open"
        focused = self.app.focused
        if self.overlay_open and self.query_one("#accounts").display:
            return "choose"
        if self.current is None or not self.work_has_focus() or self.overlay_open:
            return None
        if isinstance(focused, OptionList) and focused.highlighted is None:
            return None
        return self.current.enter_hint()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "menu":
            return int(parameters[0]) < len(self._menu_items())  # type: ignore[call-overload]
        if action == "filter":
            return self._filter_target() is not None
        if action == "tab":
            # On the menu, [ and ] turn the tabs of the item it is on; in the work pane the
            # view's own binding does, so both places share one action.
            return (
                self.query_one(Menu).has_focus
                and self.current is not None
                and self.current.has_tabs()
            )
        return True

    def action_tab(self, by: int) -> None:
        if self.current is not None and self.current.has_tabs():
            self.current.action_tab(by)  # type: ignore[attr-defined]
            self.retitle()

    def action_menu(self, index: int) -> None:
        menu = self.query_one(Menu)
        menu.highlighted = index
        self._show(self._menu_items()[index])
        self.action_focus_work()

    def action_switch_focus(self) -> None:
        if self.work_has_focus():
            self.action_focus_menu()
        else:
            self.action_focus_work()

    def action_focus_menu(self) -> None:
        self.query_one(Menu).focus()

    def action_focus_work(self) -> None:
        if self.overlay_open:
            accounts = self.query_one("#accounts", Table)
            (accounts.rows if accounts.display else self.query_one("#overlay")).focus()
        elif self.current is not None:
            self.current.focus_target().focus()

    def action_back(self) -> None:
        if self.overlay_open:
            self._close_overlay()
            self.action_focus_work()
        elif self.work_has_focus() and self.current is not None and not self.current.back():
            self.action_focus_menu()

    def action_reload(self) -> None:
        """ctrl+r: read again from the market what the view shows."""
        self.forget_reads()
        if self.current is not None:
            self.current.loaded = True
            self.current.reload()

    def _filter_target(self):
        if self.current is None or self.overlay_open or not self.work_has_focus():
            return None
        return self.current.filter_target()

    def action_filter(self) -> None:
        table = self._filter_target()
        if table is None:
            return
        before = table.filtered
        self.popup(
            "Filter",
            [
                Ask(
                    "filter",
                    "Show the rows that contain:",
                    value=before,
                    optional=True,
                    on_change=table.filter,
                )
            ],
            on_cancel=lambda: table.filter(before),
            runs=False,
        )

    def action_help(self) -> None:
        if self.overlay_open and self._overlay_title == "Keys":
            self.action_back()
            return
        text = Text()
        for key, what in KEY_MAP:
            if not what:
                text.append(f"\n{key}\n", style=f"bold {ACCENT}")
                continue
            text.append(f"  {key:<22}", style=f"bold {BODY}")
            text.append(f"{what}\n", style=DIM)
        self._open_overlay("Keys", text)

    def action_log(self) -> None:
        log = self.query_one("#log")
        log.display = not log.display

    def action_quit(self) -> None:
        self.app.action_quit_now()

    # --- the overlay: help, a command's output, text shown once -----------------------------------

    def _open_overlay(self, title: str, text: Text) -> None:
        overlay = self.query_one("#overlay", TextPane)
        self._overlay_title = title
        self.overlay_open = True
        if self.current is not None:
            self.current.hidden()
        for view in self.views.values():
            view.display = False
        overlay.display = True
        overlay.show(text)
        overlay.focus()
        self.retitle()

    def show_output(self, title: str, lines: Sequence[str]) -> None:
        """Lines for the person to read in the work pane (a command's problems or warnings);
        `esc` closes them."""
        self._open_overlay(title, plain(lines, style=BODY))

    def _close_overlay(self) -> None:
        if not self.overlay_open:
            return
        overlay = self.query_one("#overlay", TextPane)
        overlay.show("")
        overlay.display = False
        self.query_one("#accounts").display = False
        self.overlay_open = False
        if self.current is not None:
            self.current.display = True
        self.retitle()

    # --- messages and popups ------------------------------------------------------------------

    def say(self, text: str, style: str = DIM) -> None:
        """A message on the right of the key bar."""
        self.query_one(KeyBar).say(text, style)

    def popup(
        self,
        title: str,
        steps: Sequence[Step],
        on_done: Callable[[Values], None] | None = None,
        *,
        on_cancel: Callable[[], None] | None = None,
        expect: int = 0,
        runs: bool = True,
    ) -> None:
        """Ask the person in a popup. `runs`: the answers start a command, so the popup is not
        opened while another one runs. `expect`: the command asks about that many questions
        itself (a password, a code); the popup stays open for them until the command ends."""
        if runs and self.refused_while_busy():
            return

        def done(values: Values) -> None:
            started = self._started
            self._command_popup = box if expect else None
            if on_done is not None:
                on_done(values)
            if expect and self._started == started:
                # Nothing began (a refusal, a wrong answer): nothing to wait for.
                self._command_popup = None
                box.close()

        box = Popup(title, steps, on_done=done, on_cancel=on_cancel, expect=expect)
        self.app.push_screen(box)
        if not steps:
            done({})

    def ask(
        self,
        title: str,
        question: str,
        on_answer: Callable[[str], None],
        *,
        value: str = "",
        complete: Callable[[str], list[str]] | None = None,
        on_cancel: Callable[[], None] | None = None,
        runs: bool = True,
        expect: int = 0,
    ) -> None:
        """One line of text, in a popup named `title`; `runs` and `expect` as `popup` takes
        them."""
        self.popup(
            title,
            [Ask("answer", question, value=value, complete=complete)],
            lambda values: on_answer(values["answer"]),
            on_cancel=on_cancel,
            runs=runs,
            expect=expect,
        )

    def confirm(
        self,
        title: str,
        question: str,
        on_yes: Callable[[], None],
        *,
        consequence: str = "",
        destructive: bool = False,
        expect: int = 0,
    ) -> None:
        """Yes or no, naming the object (`question`) and what happens (`consequence`)."""
        self.popup(
            title,
            [Confirm(question, consequence, destructive)],
            lambda _values: on_yes(),
            expect=expect,
        )

    def _question_popup(self) -> Popup:
        """The popup a running command's question goes to: the one whose answers started it,
        or a new one named after what runs."""
        box = self._command_popup
        if box is None or box.closed:
            what = self.busy or "a question"
            box = Popup(what[:1].upper() + what[1:], [], working=f"{what}...")
            self._command_popup = box
            self.app.push_screen(box)
        return box

    def person_answer(self, prompt: str, secret: bool, reply: Callable[[str | None], None]) -> None:
        """A command asks the person: a step of the popup, masked for a secret. The answer is
        handed to the command and kept nowhere else."""
        question = presenting.text(prompt.strip())
        self._question_popup().ask(Ask("answer", question, secret=secret, optional=True), reply)

    def person_show(self, text: str, reply: Callable[[None], None]) -> None:
        """Text for the person's eyes only (a two-factor secret, recovery codes), in the popup
        until they close it."""
        shown = presenting.text(text) if "\n" not in text else shown_text(text)
        self._question_popup().ask(Show(plain(shown, style=BODY)), lambda _answer: reply(None))

    def show_once(self, title: str, question: str, text: Text) -> None:
        """Text shown once, after a command ended (a new CI token)."""
        self.popup(title, [Show(text, question)], runs=False)

    # --- the log strip --------------------------------------------------------------------------

    def log_line(self, line: str) -> None:
        self.query_one("#log", RichLog).write(plain(line))

    def listener(self, event: dict[str, Any]) -> None:
        """A command's progress event, from its worker thread."""
        line = presenting.event_line(event)
        if line is not None:
            self.from_thread(self.log_line, line)

    def from_thread(self, function: Callable[..., Any], *arguments: Any) -> None:
        # RuntimeError: the application is not running any more; what it would show is dropped.
        with contextlib.suppress(RuntimeError):
            self.app.call_from_thread(function, *arguments)

    def failed(self, result: CommandResult, *, prefix: str = "") -> None:
        lines = presenting.failure_lines(result)
        self.say(prefix + lines[0], RED)
        wait = retry_wait(result)
        if wait is not None:
            self.say(f"{prefix}the market asks to wait {wait}s; try again then", ORANGE)
        for line in lines:
            self.log_line(f"  {line}")
        if self.session.needs_sign_in(result) and self.session.account is not None:
            self.session.account = None
            self.account_changed()
            self.say(prefix + lines[0] + " — press S to sign in", RED)

    # --- running commands ------------------------------------------------------------------------

    def run_work(
        self,
        work: Callable[[Any, Any], Outcome],
        *,
        busy: str,
        done: Callable[[Outcome], None],
        keeps_message: bool = False,
    ) -> bool:
        """Run `work(person, listener)` in a worker thread; `done` gets its outcome here.
        False when another command runs: one runs at a time, and this one does not run.
        `keeps_message`: a read started by the outcome of another work (the list read again
        after a change), or under `keeping_message`, shows the message said then again once it
        ends, instead of clearing it. Any other work clears the message when it ends, so an old
        one never lingers."""
        if self.refused_while_busy():
            return False
        keeps = keeps_message and self._in_outcome
        self._message_after = self.query_one(KeyBar).said if keeps else None
        self.busy = busy
        self._started += 1
        self.say(f"{busy}...", ORANGE)
        if self._command_popup is not None and not self._command_popup.closed:
            self._command_popup.working(f"{busy}...")

        def thread() -> None:
            try:
                outcome: Any = work(self.app.person, self.listener)
            except Exception as error:  # a fault of the UI itself; a command's are results
                outcome = error
            self.from_thread(self._work_done, outcome, done)

        self.run_worker(thread, thread=True, group="work", exit_on_error=False)
        return True

    @contextlib.contextmanager
    def keeping_message(self) -> Iterator[None]:
        """Reads started inside keep the message just said, as a work's outcome does: a refusal
        that reads the lists again stays readable."""
        outer, self._in_outcome = self._in_outcome, True
        try:
            yield
        finally:
            self._in_outcome = outer

    def refused_while_busy(self) -> bool:
        """Whether a command runs now; the person is told to wait when one does."""
        if self.busy is None:
            return False
        self.say(f"wait: {self.busy}", ORANGE)
        return True

    def _work_done(self, outcome: Any, done: Callable[[Any], None]) -> None:
        self.busy = None
        after, self._message_after = self._message_after, None
        if after is None:
            self.say("")
        else:
            self.query_one(KeyBar).say_again(after)
        box, self._command_popup = self._command_popup, None
        if box is not None:
            box.close()
        if isinstance(outcome, Exception):
            self.say(f"internal error: {presenting.text(outcome)}", RED)
            return
        self._in_outcome = True
        try:
            done(outcome)
        finally:
            self._in_outcome = False
        self.screen.refresh_bindings()

    def run(
        self,
        command: Sequence[str],
        *,
        busy: str,
        done: Callable[[CommandResult], None],
        changes: bool = True,
        reads: bool = False,
    ) -> bool:
        """Run a command, with the signed-in market for a market command; False when another
        command runs, and this one does not. `changes`: it may change what the market lists,
        so what was read (`load`) is read again once it ends, whatever its outcome (a refusal
        such as `revision_conflict` says the lists are stale)."""
        if self.refused_while_busy():
            return False
        words = self.session.with_market(command)
        self.log_line(f"$ epicstaff-plugin {self.shown_command(words)}")
        runner = self.session.runner

        def finished(result: CommandResult) -> None:
            if changes:
                self.forget_reads()
            done(result)

        return self.run_work(
            lambda person, listener: runner(words, person=person, listener=listener),
            busy=busy,
            done=finished,
            keeps_message=reads,
        )

    # --- reading from the market -----------------------------------------------------------------

    def load(
        self,
        command: Sequence[str],
        *,
        busy: str,
        done: Callable[[CommandResult], None],
        fresh: bool = False,
    ) -> bool:
        """Read what the market lists. Within `KEPT_SECONDS` of the last read for this account,
        `done` gets that answer and the market is not asked, unless `fresh` (what a decision is
        taken on: the market is asked, and its answer kept). A read already asked (or waiting to
        be retried) is not asked twice: this one is dropped, and the one asked shows the answer.
        A market that refuses for too many requests is asked once more after the wait it names.
        False when another command runs, and nothing is read."""
        key = tuple(command)
        self._prune()
        kept = None if fresh else self._kept.get(key)
        if kept is not None:
            done(kept[1])
            return True
        if key in self._loading:
            self.say(f"already {busy}; wait", ORANGE)
            return True
        return self._read(key, busy=busy, done=done, retried=False)

    def _read(
        self,
        key: tuple[str, ...],
        *,
        busy: str,
        done: Callable[[CommandResult], None],
        retried: bool,
    ) -> bool:
        generation = self.account_generation

        def finished(result: CommandResult) -> None:
            self._loading.discard(key)
            if generation != self.account_generation:
                return  # read for the account before: not shown, not kept
            wait = retry_wait(result)
            if wait is not None and not retried:
                self._loading.add(key)
                self.say(f"the market asks to wait {wait}s; reading again then", ORANGE)
                self.set_timer(wait, lambda: self._retry(key, busy, done, generation))
                return
            if result.ok:
                self._prune()
                self._kept[key] = (time.monotonic(), result)
            done(result)

        started = self.run(key, busy=busy, done=finished, changes=False, reads=True)
        if started:
            self._loading.add(key)
        return started

    def _retry(
        self,
        key: tuple[str, ...],
        busy: str,
        done: Callable[[CommandResult], None],
        generation: int,
    ) -> None:
        if generation != self.account_generation:
            # Another account since: its own read of the same list may be waiting under the
            # same key, and is not touched.
            return
        self._loading.discard(key)
        if not self._read(key, busy=busy, done=done, retried=True):
            self.say("not read again: another command is running; ctrl+r reads it", ORANGE)

    def _prune(self) -> None:
        """Drop the reads older than `KEPT_SECONDS`: what is kept stays small."""
        now = time.monotonic()
        for key in [key for key, (at, _result) in self._kept.items() if now - at >= KEPT_SECONDS]:
            del self._kept[key]

    def forget_reads(self) -> None:
        """What was read is read again when next shown (a change, ctrl+r, another account)."""
        self._kept.clear()

    def _keep_check(self) -> None:
        """The start's `market whoami` of this account is the Account view's first read; it is
        taken once, so a later account change never takes it as fresh."""
        checked, account = self.session.checked, self.session.account
        self.session.checked = None
        if (
            checked is not None
            and account is not None
            and checked[1].ok
            and (checked[0].market, checked[0].profile) == (account.market, account.profile)
        ):
            self._kept[WHOAMI] = (time.monotonic(), checked[1])

    def shown_command(self, words: Sequence[str]) -> str:
        """A command line as it may be shown: a command that takes a secret (a setup link's
        token) shows its path alone."""
        found = self.session.catalog.command_of(words)
        if found is not None and found.has_secret:
            return f"{found.path} …"
        return shlex.join(words)

    def watch(self, name: str, work: Callable[[], None], finished: Callable[[], None]) -> None:
        """Follow something in the background (a build): shown in the header until it ends."""
        self.watches.add(name)

        def thread() -> None:
            try:
                work()
            finally:
                self.from_thread(self._watch_done, name, finished)

        self.run_worker(thread, thread=True, group="watch", exit_on_error=False)

    def _watch_done(self, name: str, finished: Callable[[], None]) -> None:
        self.watches.discard(name)
        finished()

    def edit_text(
        self, text: str, suffix: str, *, instead: str = "`:market dev listing draft`"
    ) -> str | None:
        """Edit text in the person's editor, the UI suspended meanwhile. `instead`: the command
        that does it where no editor can open."""
        try:
            with self.app.suspend():
                return edit_in_editor(text, suffix)
        except SuspendNotSupported:
            self.say(f"cannot open an editor here: use {instead}", RED)
        except EditorError as error:
            self.say(f"not saved: {presenting.text(error)}", RED)
        return None

    # --- the command line ---------------------------------------------------------------------------

    def action_command(self) -> None:
        self.ask(
            "Command",
            "Run a command (epicstaff-plugin …):",
            self._run_command_line,
            complete=self.session.catalog.completions,
        )

    def _run_command_line(self, text: str) -> None:
        try:
            words = shlex.split(text)
        except ValueError as error:
            self.say(f"cannot read the command: {presenting.text(error)}", RED)
            return
        if words[:1] == ["epicstaff-plugin"]:
            words = words[1:]
        words = [word for word in words if word not in DROPPED_WORDS]
        if not words:
            return
        refusal = self.session.catalog.refusal(words)
        if refusal is not None:
            self.say(refusal, RED)
            return
        title = presenting.text(": " + self.shown_command(words))

        def done(result: CommandResult) -> None:
            self._open_overlay(title, result_lines(result))
            if result.ok:
                self.say(
                    f"✓ {title.lstrip(': ')}",
                    ORANGE if presenting.pending_action_line(result.data) else DIM,
                )
            else:
                self.failed(result)

        command = self.session.catalog.command_of(words)
        self.run(words, busy=command.path if command is not None else words[0], done=done)

    # --- account and folder --------------------------------------------------------------------------

    def action_accounts(self) -> None:
        """Every sign-in kept here, to switch to; the last row signs in to another account.
        Not while a command runs: its result belongs to the account it began as."""
        if self.refused_while_busy():
            return
        current = self.session.account
        if current is not None and current.from_environment:
            self.say(
                f"{TOKEN_ENVIRONMENT_VARIABLE} is set: every command uses it, so switching "
                "account is off; unset it to choose a kept sign-in",
                ORANGE,
            )
            return
        try:
            kept_accounts = self.session.kept_accounts()
        except CredentialsError as error:
            self.say(presenting.text(error), RED)
            return
        rows = []
        for kept in kept_accounts:
            gone = kept["expired"]
            chosen = current is not None and (current.market, current.profile) == (
                kept["market"],
                kept["profile"],
            )
            rows.append(
                Row(
                    f"{kept['market']} {kept['profile']}",
                    (
                        presenting.text(kept["market"]),
                        presenting.text(kept["email"]),
                        presenting.text(kept["role"]),
                        presenting.text(kept["profile"]),
                        "expired" if gone else when(kept.get("expires_at")) or "-",
                    ),
                    mark=OK if chosen else NONE,
                    data={**kept, "expired": gone},
                )
            )
        rows.append(Row(NEW_ACCOUNT, ("sign in to another account…", "", "", "", ""), data={}))
        accounts = self.query_one("#accounts", Table)
        chosen_key = f"{current.market} {current.profile}" if current is not None else None
        accounts.set_rows(rows, select=chosen_key)
        self._overlay_title = "Accounts"
        self.overlay_open = True
        if self.current is not None:
            self.current.hidden()
        for view in self.views.values():
            view.display = False
        self.query_one("#overlay").display = False
        accounts.display = True
        accounts.rows.focus()
        self.retitle()
        self.refresh_bindings()

    def _account_chosen(self, row: Row) -> None:
        if row.key == NEW_ACCOUNT:
            self.sign_in()
        elif row.data.get("expired"):
            self.sign_in(prefill={"url": row.data["market"], "email": row.data.get("email") or ""})
        else:
            self.switch_account(account_of(row.data))

    def switch_account(self, account: Account) -> None:
        """Work as another kept sign-in: no password, it is kept here already."""
        if self.refused_while_busy():
            return
        self._close_overlay()
        current = self.session.account
        if current is not None and (current.market, current.profile) == (
            account.market,
            account.profile,
        ):
            self.action_focus_work()
            return
        self.session.signed_in(account)
        self.account_changed()
        self.say(
            f"working as {presenting.text(account.email)} at {presenting.text(account.market)}"
            f" (profile {presenting.text(account.profile)})"
        )
        self.action_focus_work()

    def sign_in(self, *, prefill: dict[str, str] | None = None) -> None:
        if self.refused_while_busy():
            return
        self._close_overlay()

        def signed_in(account: Any) -> None:
            if account is None:
                return  # cancelled: the account did not change
            self.say(f"signed in to {presenting.text(account.market)}", DIM)
            self.account_changed()

        self.app.push_screen(StartScreen(self.session, signing_in=True, prefill=prefill), signed_in)

    def sign_out(self) -> None:
        def done(result: CommandResult) -> None:
            if not result.ok:
                self.failed(result)
                return
            self.session.signed_out()
            self.say("signed out")
            self.account_changed()

        self.run(["market", "logout"], busy="signing out", done=done)

    def account_changed(self) -> None:
        self.account_generation += 1
        self.forget_reads()
        self._loading.clear()
        self._header()
        for view in self.views.values():
            view.account_changed()
        self._fill_menu()
        if self.current is not None:
            self.current.shown()
        self._resume_watch()
        self.refresh_bindings()

    def folder_changed(self) -> None:
        self._header()
        self.views[FolderView.NAME].reload()
        self._resume_watch()
        self.refresh_bindings()

    def _resume_watch(self) -> None:
        """While the folder's uploaded build is still in the market check, follow it."""
        values = self.session.values()
        folder = self.session.folder
        release, state = values.get("uploaded_release"), values.get("uploaded_release_state")
        if (
            folder is None
            or not release
            or not still_checked(state)
            or self.session.account is None
        ):
            return
        plugins = self.views[PluginsView.NAME]
        assert isinstance(plugins, PluginsView)
        plugins.watch_build(release, state)

    def show_build(self, plugin: str, release: str, version: str, state: str) -> None:
        """After an upload: Plugins, the plugin, its Builds tab, the new build selected and
        watched."""
        plugins = self.views[PluginsView.NAME]
        assert isinstance(plugins, PluginsView)
        plugins.loads_itself()
        names = self._menu_items()
        self.query_one(Menu).highlighted = names.index(PluginsView.NAME)
        self._show(PluginsView.NAME)
        plugins.open_plugin(plugin, select=release)
        if still_checked(state):
            plugins.watch_build(release, state)
        self.action_focus_work()
