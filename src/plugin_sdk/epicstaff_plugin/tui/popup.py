"""Popups: every question the terminal UI asks, in a bordered box over the dimmed panes.

A popup steps through its fields one at a time ("step 2 of 3"):

- `Ask`: a line of text, Tab-completed when it has a `complete` (a path, a command line);
- `Pick`: one choice of a list;
- `PickMany`: any number of choices, as `[x]` checkboxes;
- `Confirm`: yes or no, naming the object and what happens, in red when it destroys something;
- `Show`: text shown once (a CI token, a two-factor secret, recovery codes).

`esc` goes back a step, and on the first one cancels.

The answers usually start a command. When that command asks the person something (a password, a
two-factor code), the question is added to the same popup as its next step (`ask`), masked for a
secret. Meanwhile the popup says what runs, and the main screen closes it when the command ends.

Every text shown passes `plain`. A secret is masked, cleared from its field as soon as it is
given, and never kept by the popup.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from epicstaff_plugin.tui.catalog import completed
from epicstaff_plugin.tui.widgets import (
    ACCENT,
    BACKGROUND,
    BODY,
    BORDER,
    DIM,
    ORANGE,
    RED,
    RowList,
    plain,
)

SHOWN_ONCE = "shown once — copy it now: it is not kept, and not shown again"
MAX_CANDIDATES = 12

Values = dict[str, Any]


@dataclass(frozen=True)
class Choice:
    """One choice of a list: the value answered, and a line of help after it."""

    value: str
    help: str = ""


@dataclass
class Ask:
    """A line of text. `value` fills it, from the answers so far when it is a function."""

    name: str
    question: str
    value: str | Callable[[Values], str] = ""
    secret: bool = False
    complete: Callable[[str], list[str]] | None = None
    optional: bool = False
    on_change: Callable[[str], None] | None = None
    check: Callable[[str], str | None] | None = None
    """Why an answer is refused (said under the field, which stays), or None to take it."""


@dataclass
class Pick:
    """One choice of a list."""

    name: str
    question: str
    choices: Sequence[Choice]
    default: str | None = None


@dataclass
class PickMany:
    """Any number of choices of a list; at least one unless `optional`."""

    name: str
    question: str
    choices: Sequence[Choice]
    selected: frozenset[str] = frozenset()
    optional: bool = False


@dataclass
class Confirm:
    """Yes or no. `question` names the object, `consequence` what happens."""

    question: str
    consequence: str = ""
    destructive: bool = False
    name: str = "confirm"


@dataclass
class Show:
    """Text for the person's eyes only, until they close it."""

    text: Text
    question: str = ""
    name: str = "shown"


Step = Ask | Pick | PickMany | Confirm | Show


def choices(values: Sequence[str]) -> list[Choice]:
    return [Choice(value) for value in values]


class Popup(ModalScreen[None]):
    DEFAULT_CSS = f"""
    Popup {{ align: center middle; background: #000000 55%; }}
    #popup-box {{
        width: 76; max-width: 96%; height: auto; max-height: 90%;
        border: round {ACCENT}; border-title-color: {ACCENT}; border-title-style: bold;
        border-subtitle-color: {DIM}; background: {BACKGROUND}; padding: 0 1;
    }}
    #popup-box.destructive {{ border: round {RED}; border-title-color: {RED}; }}
    #popup-question {{ height: auto; color: {BODY}; }}
    #popup-body {{ height: auto; margin-top: 1; }}
    #popup-body > Input {{ height: 1; border: none; padding: 0 1; background: {BORDER}; color: {BODY}; }}
    #popup-body > Input:focus {{ border: none; background-tint: {BACKGROUND} 0%; }}
    #popup-body > Input > .input--cursor {{ background: {BODY}; color: {BACKGROUND}; }}
    #popup-body > RowList {{ height: auto; max-height: 12; border: none; padding: 0; background: {BACKGROUND}; }}
    #popup-body > RowList:focus {{ border: none; background-tint: {BACKGROUND} 0%; }}
    #popup-body > RowList > .option-list--option-highlighted {{ background: {ACCENT}; color: #ffffff; text-style: none; }}
    #popup-note {{ height: auto; color: {DIM}; }}
    #popup-error {{ height: auto; color: {RED}; }}
    #popup-keys {{ dock: bottom; height: 1; padding: 0 1; background: {BACKGROUND}; }}
    """
    BINDINGS = [
        Binding("escape", "back", "back", show=False, priority=True),
        Binding("tab", "complete", "complete", show=False, priority=True),
        # Under a modal screen the main screen's ctrl+c does not apply.
        Binding("ctrl+c", "quit", "quit", show=False, priority=True),
    ]

    def __init__(
        self,
        title: str,
        steps: Sequence[Step],
        *,
        on_done: Callable[[Values], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
        expect: int = 0,
        working: str = "working...",
    ):
        """`expect`: how many questions the command the answers start is likely to ask, for
        the step count; the popup then stays open until the main screen closes it."""
        super().__init__()
        self.title_text = title
        self.steps = list(steps)
        self.index = 0
        self.values: Values = {}
        self.expect = expect
        self._on_done = on_done
        self._on_cancel = on_cancel
        self._working = working
        self._asked = 0
        self._waiting: tuple[Step, Callable[[Any], None]] | None = None
        self._field: Widget | None = None
        self._picked: set[str] = set()
        self.closed = False

    def compose(self) -> ComposeResult:
        with Vertical(id="popup-box"):
            yield Static(id="popup-question")
            yield Vertical(id="popup-body")
            yield Static(id="popup-note")
            yield Static(id="popup-error")
        yield Static(id="popup-keys")

    def on_mount(self) -> None:
        self.query_one("#popup-box").border_title = plain(f" {self.title_text} ")
        if self._waiting is not None:
            self._show(self._waiting[0])
        elif self.steps:
            self._show(self.steps[0])
        else:
            self.working(self._working)

    # --- what is shown --------------------------------------------------------------------------

    @property
    def step(self) -> Step | None:
        """The step the person answers now; None while a command runs."""
        if self._waiting is not None:
            return self._waiting[0]
        return self.steps[self.index] if self.index < len(self.steps) else None

    def _show(self, step: Step) -> None:
        box = self.query_one("#popup-box")
        number = len(self.steps) + self._asked if self._waiting is not None else self.index + 1
        if self.expect or self._asked:
            # The command decides how many questions it asks (a code or not): no total.
            subtitle = f" step {number} "
        else:
            subtitle = f" step {number} of {len(self.steps)} " if len(self.steps) > 1 else ""
        box.border_subtitle = plain(subtitle)
        box.set_class(isinstance(step, Confirm) and step.destructive, "destructive")
        self._error("")
        self._note("")
        question = self.query_one("#popup-question", Static)
        question.update(plain(step.question, style=BODY))
        if isinstance(step, Show):
            question.update(step.text)
        field = self._body(step)
        body = self.query_one("#popup-body")
        body.remove_children()
        body.display = field is not None
        self._field = field
        if field is not None:
            body.mount(field)
            field.focus()
        else:
            self.set_focus(None)
        self._keys(step)

    def _body(self, step: Step) -> Widget | None:
        if isinstance(step, Ask):
            remembered = self.values.get(step.name)
            if isinstance(remembered, str) and not step.secret:
                value = remembered
            else:
                value = step.value(self.values) if callable(step.value) else step.value
            field = Input(value=value, password=step.secret, compact=True)
            field.cursor_position = len(value)
            return field
        if isinstance(step, Pick):
            options = RowList(*(_option(choice) for choice in step.choices))
            values = [choice.value for choice in step.choices]
            chosen = self.values.get(step.name, step.default)
            options.highlighted = values.index(chosen) if chosen in values else 0
            return options
        if isinstance(step, PickMany):
            remembered = self.values.get(step.name)
            self._picked = set(remembered if isinstance(remembered, list) else step.selected)
            options = RowList(*self._checkboxes(step))
            options.highlighted = 0
            return options
        if isinstance(step, Confirm):
            if step.consequence:
                self._note(step.consequence, RED if step.destructive else DIM)
            return None
        self._note(SHOWN_ONCE, ORANGE)
        return None

    def _checkboxes(self, step: PickMany) -> list[Option]:
        return [
            _option(choice, mark="[x] " if choice.value in self._picked else "[ ] ")
            for choice in step.choices
        ]

    def _keys(self, step: Step | None) -> None:
        back = "cancel" if self._waiting is not None or self.index == 0 else "back"
        keys: list[tuple[str, str]]
        if step is None:
            keys = [("esc", "hide"), ("ctrl+c", "quit")]
        elif isinstance(step, Ask):
            completes = [("tab", "complete")] if step.complete else []
            keys = [("enter", "ok"), *completes, ("esc", back)]
        elif isinstance(step, Pick):
            keys = [("↑↓ j k", "move"), ("enter", "choose"), ("esc", back)]
        elif isinstance(step, PickMany):
            keys = [
                ("↑↓ j k", "move"),
                ("space", "tick"),
                ("a", "all / none"),
                ("enter", "ok"),
                ("esc", back),
            ]
        elif isinstance(step, Confirm):
            keys = [("y" if step.destructive else "y / enter", "yes"), ("n / esc", "no")]
        else:
            keys = [("enter", "close")]
        line = Text()
        for key, what in keys:
            if line:
                line.append("  ")
            line.append(key, style=f"bold {ACCENT}")
            line.append(f" {what}", style=DIM)
        self.query_one("#popup-keys", Static).update(line)

    def _note(self, text: str, style: str = DIM) -> None:
        self.query_one("#popup-note", Static).update(plain(text, style=style))

    def _error(self, text: str) -> None:
        self.query_one("#popup-error", Static).update(plain(text, style=RED))

    def working(self, text: str) -> None:
        """While the command the answers started runs: what it does, no field; esc hides it."""
        self._working = text
        if not self.is_mounted or self._waiting is not None:
            return  # shown when mounted, or once the question waiting now is answered
        box = self.query_one("#popup-box")
        box.border_subtitle = plain("")
        box.set_class(False, "destructive")
        self.query_one("#popup-question", Static).update(plain(text, style=ORANGE))
        body = self.query_one("#popup-body")
        body.remove_children()
        body.display = False
        self._field = None
        self._note("")
        self._error("")
        self._keys(None)

    # --- answers --------------------------------------------------------------------------------

    @on(Input.Submitted)
    def _typed(self, event: Input.Submitted) -> None:
        event.stop()
        step = self.step
        if not isinstance(step, Ask):
            return
        value = event.input.value
        if step.secret:
            event.input.value = ""
        if not step.optional and not value.strip():
            self._error("type an answer, or esc")
            return
        problem = step.check(value) if step.check is not None and value.strip() else None
        if problem is not None:
            self._error(problem)
            return
        self._answered(step, value)

    @on(Input.Changed)
    def _changed(self, event: Input.Changed) -> None:
        event.stop()
        step = self.step
        if isinstance(step, Ask) and step.on_change is not None:
            step.on_change(event.value)

    @on(OptionList.OptionSelected)
    def _selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        step = self.step
        if isinstance(step, Pick):
            self._answered(step, step.choices[event.option_index].value)
        elif isinstance(step, PickMany):
            picked = [choice.value for choice in step.choices if choice.value in self._picked]
            if not picked and not step.optional:
                self._error("choose at least one: space ticks the highlighted one")
                return
            self._answered(step, picked)

    def on_key(self, event: events.Key) -> None:
        step = self.step
        if isinstance(step, PickMany) and event.key in ("space", "a"):
            event.stop()
            event.prevent_default()
            self._toggle(step, every=event.key == "a")
        elif isinstance(step, Confirm) and event.key in ("y", "n", "enter"):
            if event.key == "enter" and step.destructive:
                return  # only `y` destroys something
            event.stop()
            event.prevent_default()
            if event.key == "n":
                self.action_back()
            else:
                self._answered(step, True)
        elif isinstance(step, Show) and event.key == "enter":
            event.stop()
            event.prevent_default()
            self.query_one("#popup-question", Static).update(plain(""))
            self._answered(step, None)

    def _toggle(self, step: PickMany, *, every: bool) -> None:
        options = self._field
        if not isinstance(options, OptionList):
            return
        highlighted = options.highlighted
        if every:
            all_values = {choice.value for choice in step.choices}
            self._picked = set() if self._picked == all_values else all_values
        elif highlighted is not None:
            self._picked ^= {step.choices[highlighted].value}
        options.set_options(self._checkboxes(step))
        options.highlighted = highlighted
        self._error("")

    def _answered(self, step: Step, value: Any) -> None:
        if self._waiting is not None:
            _step, reply = self._waiting
            self._waiting = None
            self.working(self._working)
            reply(value)
            return
        self.values[step.name] = value
        self.index += 1
        if self.index < len(self.steps):
            self._show(self.steps[self.index])
            return
        values, self.values = self.values, {}
        if self.expect:
            self.working(self._working)
        else:
            self.close()
        if self._on_done is not None:
            self._on_done(values)

    def action_back(self) -> None:
        if self._waiting is not None:
            # No answer to the running command's question: the command stops.
            _step, reply = self._waiting
            self._waiting = None
            self.working(self._working)
            reply(None)
            return
        if self.step is None:
            # The command runs on: hide the popup, so the UI can be used meanwhile. A later
            # question of the command opens a new popup; the key bar says what runs.
            self.close()
            return
        if self.index > 0:
            self.index -= 1
            self._show(self.steps[self.index])
            return
        self.close()
        if self._on_cancel is not None:
            self._on_cancel()

    def action_complete(self) -> None:
        step = self.step
        field = self._field
        if not isinstance(step, Ask) or step.complete is None or not isinstance(field, Input):
            return
        candidates = step.complete(field.value)
        field.value = completed(field.value, candidates)
        field.cursor_position = len(field.value)
        if len(candidates) > 1:
            more = " …" if len(candidates) > MAX_CANDIDATES else ""
            self._note("  ".join(candidates[:MAX_CANDIDATES]) + more)
        else:
            self._note("")

    # --- the running command's questions --------------------------------------------------------

    def ask(self, step: Step, reply: Callable[[Any], None]) -> None:
        """A question of the command these answers started, as the popup's next step; `reply`
        gets the answer, or None when the person cancels."""
        self._asked += 1
        self._waiting = (step, reply)
        if self.is_mounted:
            self._show(step)

    def close(self) -> None:
        """Close the popup and forget its answers and what it showed; a question still waiting
        gets no answer."""
        if self.closed:
            return
        self.closed = True
        if isinstance(self._field, Input):
            self._field.value = ""
        self.values = {}
        self.steps = []
        waiting, self._waiting = self._waiting, None
        if waiting is not None:
            waiting[1](None)
        if self.is_current:
            self.dismiss()
        # Under another screen: it leaves the stack when it is on top again (`on_screen_resume`).

    def on_screen_resume(self) -> None:
        if self.closed:
            self.dismiss()

    def action_quit(self) -> None:
        self.app.action_quit_now()  # type: ignore[attr-defined]


def _option(choice: Choice, *, mark: str = "") -> Option:
    line = plain(mark + choice.value, style=BODY)
    if choice.help:
        line.append_text(plain(f"  {choice.help}", style=DIM))
    return Option(line)
