"""The terminal UI's building blocks, all text: a table of rows, a scrolling text pane, tabs, the
prompt line every question and confirmation is asked on, the key bar, and the octopus.

The rule for every widget of the UI: a string is never handed to a widget as it is. Textual
reads a plain `str` as markup in a label, an option, a border title and a table cell, and markup
can style or hide text and attach actions run on a click (`[@click=...]`). So every text a widget
shows goes through `plain`, which makes a `rich.text.Text` that is only ever shown as written, and
`notify` is never used. Text from a package, a file or a market has also passed `presenting.text`
(or `shown_text`), which drops control and bidirectional characters.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.reactive import reactive
from textual.widgets import Input, Label, OptionList, Static
from textual.widgets.option_list import Option

from epicstaff_plugin.tui import octopus

ACCENT = "#685fff"
BACKGROUND = "#212325"
BORDER = "#3a3e48"
BODY = "#d9d9de"
DIM = "#9a9aa1"
GREEN = "#2aba6b"
ORANGE = "#ff8f3f"
RED = "#dc5b60"

OK = "ok"
BUSY = "busy"
FAILED = "failed"
NONE = "none"
MARKS = {OK: ("✓", GREEN), BUSY: ("◐", ORANGE), FAILED: ("✗", RED), NONE: ("○", DIM)}
SPINNER = "◐◓◑◒"
MAX_COLUMN_WIDTH = 40
GAP = "  "
CRUMB = " \u203a "
"""Between the parts of a work pane's title: `Plugins > weather > Builds`, drawn as a chevron."""


def plain(lines: str | Sequence[str], style: str = "") -> Text:
    """Lines as text that is never read as markup: what every widget is given instead of a
    `str`."""
    return Text(lines if isinstance(lines, str) else "\n".join(lines), style=style)


def mark(kind: str) -> Text:
    symbol, colour = MARKS.get(kind, MARKS[NONE])
    return Text(symbol, style=colour)


# --- a table ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    key: str
    cells: tuple[str, ...]
    mark: str | None = None
    """`OK`, `BUSY`, `FAILED`, `NONE`, or None for no mark column."""
    data: Any = None


class RowList(OptionList):
    """The rows of a table; the highlighted one is the selection."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]


class Table(Vertical):
    """A header line and rows in aligned columns, filtered by `/`."""

    DEFAULT_CSS = f"""
    Table {{ height: 1fr; }}
    Table > .table-header {{ color: {DIM}; height: 1; padding: 0 1; }}
    Table > RowList {{ border: none; padding: 0; height: 1fr; background: {BACKGROUND}; }}
    Table > RowList:focus {{ border: none; background-tint: {BACKGROUND} 0%; }}
    Table > RowList > .option-list--option {{ padding: 0 1; color: {BODY}; }}
    Table > RowList > .option-list--option-highlighted {{
        background: {BORDER}; color: {BODY}; text-style: none;
    }}
    Table > RowList:focus > .option-list--option-highlighted {{
        background: {ACCENT}; color: #ffffff; text-style: none;
    }}
    """

    def __init__(self, headers: Sequence[str], *, empty: str = "(none)", id: str | None = None):
        super().__init__(id=id)
        self._headers = tuple(headers)
        self._empty = empty
        self._rows: list[Row] = []
        self._shown: list[Row] = []
        self._filter = ""

    def compose(self) -> ComposeResult:
        yield Static(classes="table-header")
        yield RowList()

    @property
    def rows(self) -> RowList:
        return self.query_one(RowList)

    @property
    def current(self) -> Row | None:
        index = self.rows.highlighted
        return self._shown[index] if index is not None and index < len(self._shown) else None

    @property
    def all_rows(self) -> list[Row]:
        return list(self._rows)

    def set_headers(self, headers: Sequence[str]) -> None:
        self._headers = tuple(headers)
        if self.is_mounted:
            self._draw(self.current.key if self.current is not None else None)

    def set_rows(self, rows: Sequence[Row], *, select: str | None = None) -> None:
        """Show `rows`, keeping the selection on the same key, or on `select`."""
        keep = select or (self.current.key if self.current is not None else None)
        self._rows = list(rows)
        self._draw(keep)

    def set_empty(self, text: str) -> None:
        self._empty = text
        if not self._rows:
            self._draw(None)

    def filter(self, text: str) -> None:
        self._filter = text.lower()
        self._draw(self.current.key if self.current is not None else None)

    @property
    def filtered(self) -> str:
        return self._filter

    def select(self, key: str) -> None:
        for index, row in enumerate(self._shown):
            if row.key == key:
                self.rows.highlighted = index

    def _draw(self, keep: str | None) -> None:
        self._shown = [
            row
            for row in self._rows
            if not self._filter or self._filter in " ".join(row.cells).lower()
        ]
        marked = any(row.mark is not None for row in self._rows)
        widths = _widths(self._headers, [row.cells for row in self._shown])
        header = Text("  " if marked else "", style=DIM)
        header.append(_line(self._headers, widths))
        self.query_one(".table-header", Static).update(header)
        options: list[Option] = []
        for row in self._shown:
            line = Text()
            if marked:
                line.append_text(mark(row.mark or NONE))
                line.append(" ")
            line.append(_line(row.cells, widths))
            options.append(Option(line))
        if not options:
            note = self._empty if not self._filter else f"nothing matches /{self._filter}"
            options.append(Option(plain(note, style=DIM), disabled=True))
        self.rows.set_options(options)
        if self._shown:
            keys = [row.key for row in self._shown]
            self.rows.highlighted = keys.index(keep) if keep in keys else 0


def _widths(headers: Sequence[str], cells: Sequence[Sequence[str]]) -> list[int]:
    widths = [len(header) for header in headers]
    for row in cells:
        for index, cell in enumerate(row[: len(widths)]):
            widths[index] = min(max(widths[index], len(cell)), MAX_COLUMN_WIDTH)
    return widths


def _line(cells: Sequence[str], widths: Sequence[int]) -> str:
    parts = []
    for index, width in enumerate(widths):
        cell = cells[index] if index < len(cells) else ""
        cell = cell if len(cell) <= width else cell[: width - 1] + "…"
        parts.append(cell.ljust(width) if index < len(widths) - 1 else cell)
    return GAP.join(parts)


# --- text -------------------------------------------------------------------------------------


class TextPane(VerticalScroll):
    """Lines to read, scrolled with the arrows or j/k."""

    BINDINGS = [
        Binding("j", "scroll_down", "Down", show=False),
        Binding("k", "scroll_up", "Up", show=False),
    ]
    DEFAULT_CSS = f"""
    TextPane {{ height: 1fr; padding: 0 1; color: {BODY}; background: {BACKGROUND}; }}
    TextPane > Static {{ width: 100%; }}
    """

    def __init__(self, *, id: str | None = None, can_focus: bool = True):
        super().__init__(id=id)
        self.can_focus = can_focus

    def compose(self) -> ComposeResult:
        yield Static()

    def show(self, text: Text | str | Sequence[str], style: str = "") -> None:
        shown = text if isinstance(text, Text) else plain(text, style=style)
        self.query_one(Static).update(shown)
        self.scroll_home(animate=False)

    @property
    def text(self) -> str:
        content = self.query_one(Static).content
        return str(content)


class Tabs(Static):
    """`Builds │ Listing │ Versions`, the active one in the accent."""

    DEFAULT_CSS = "Tabs { height: 1; padding: 0 1; }"

    def __init__(self, names: Sequence[str], *, id: str | None = None):
        super().__init__(id=id)
        self.names = tuple(names)
        self.active = 0

    def on_mount(self) -> None:
        self._draw()

    def set_names(self, names: Sequence[str]) -> None:
        self.names = tuple(names)
        self.active = min(self.active, len(self.names) - 1)
        self._draw()

    def step(self, by: int) -> str:
        self.active = (self.active + by) % len(self.names)
        self._draw()
        return self.names[self.active]

    def show_tab(self, name: str) -> None:
        if name in self.names:
            self.active = self.names.index(name)
            self._draw()

    @property
    def current(self) -> str:
        return self.names[self.active]

    def _draw(self) -> None:
        line = Text()
        for index, name in enumerate(self.names):
            if index:
                line.append(" │ ", style=BORDER)
            line.append(name, style=f"bold {ACCENT}" if index == self.active else DIM)
        self.update(line)


# --- the prompt line ----------------------------------------------------------------------------


class PromptInput(Input):
    BINDINGS = [
        Binding("tab", "complete", "Complete", show=False, priority=True),
        Binding("escape", "cancel", "Cancel", show=False),
    ]

    def action_complete(self) -> None:
        self.parent.complete()  # type: ignore[union-attr]

    def action_cancel(self) -> None:
        self.parent.cancel()  # type: ignore[union-attr]


Answer = Callable[[str], None]


class PromptLine(Horizontal):
    """One line above the key bar: a question with its answer typed after it, a `y/n`
    confirmation, or the last message. A masked answer is cleared as soon as it is given."""

    can_focus = False
    DEFAULT_CSS = f"""
    PromptLine {{ height: 1; padding: 0 1; background: {BACKGROUND}; }}
    PromptLine > Label {{ width: auto; color: {ACCENT}; }}
    PromptLine > PromptInput {{
        width: 1fr; height: 1; border: none; padding: 0; background: {BACKGROUND};
        color: {BODY};
    }}
    PromptLine > PromptInput:focus {{ border: none; background-tint: {BACKGROUND} 0%; }}
    PromptLine > PromptInput > .input--cursor {{ background: {BODY}; color: {BACKGROUND}; }}
    """

    def __init__(self, *, id: str | None = None):
        super().__init__(id=id)
        self._on_answer: Answer | None = None
        self._on_cancel: Callable[[], None] | None = None
        self._on_yes: Callable[[], None] | None = None
        self._complete: Callable[[str], list[str]] | None = None
        self._on_change: Answer | None = None
        self._returns_to: Any = None
        self.asking = False

    def compose(self) -> ComposeResult:
        yield Label(id="prompt-label")
        yield PromptInput(id="prompt-input", compact=True)

    def on_mount(self) -> None:
        self.query_one(PromptInput).display = False

    def say(self, text: str, style: str = DIM) -> None:
        """A message, shown while nothing is asked."""
        if not self.asking:
            self.query_one(Label).update(plain(text, style=style))

    def ask(
        self,
        question: str,
        on_answer: Answer,
        *,
        on_cancel: Callable[[], None] | None = None,
        secret: bool = False,
        value: str = "",
        complete: Callable[[str], list[str]] | None = None,
        on_change: Answer | None = None,
    ) -> None:
        self._start(on_cancel)
        self._on_answer, self._complete, self._on_change = on_answer, complete, on_change
        self.query_one(Label).update(plain(f"{question} ", style=ACCENT))
        field = self.query_one(PromptInput)
        field.password = secret
        field.value = value
        field.cursor_position = len(value)
        field.display = True
        field.focus()

    def confirm(
        self, question: str, on_yes: Callable[[], None], *, on_no: Callable[[], None] | None = None
    ) -> None:
        self._start(on_no)
        self._on_yes = on_yes
        line = Text(f"{question} ", style=ACCENT)
        line.append("y/n", style=f"bold {BODY}")
        self.query_one(Label).update(line)
        self.can_focus = True
        self.focus()

    @property
    def confirming(self) -> bool:
        return self.asking and self._on_yes is not None

    @property
    def completes(self) -> bool:
        return self._complete is not None

    def complete(self) -> None:
        field = self.query_one(PromptInput)
        if self._complete is None:
            return
        from epicstaff_plugin.tui.catalog import completed

        candidates = self._complete(field.value)
        field.value = completed(field.value, candidates)
        field.cursor_position = len(field.value)
        if len(candidates) > 1:
            self.app.screen.post_message(Candidates(candidates))

    def cancel(self) -> None:
        on_cancel = self._on_cancel
        self._finish()
        if on_cancel is not None:
            on_cancel()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        answer = event.value
        on_answer = self._on_answer
        self._finish()
        if on_answer is not None:
            on_answer(answer)

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        if self._on_change is not None:
            self._on_change(event.value)

    def on_key(self, event: events.Key) -> None:
        if not self.asking or self._on_yes is None or self.query_one(PromptInput).has_focus:
            return
        event.stop()
        event.prevent_default()
        if event.key == "y":
            on_yes = self._on_yes
            self._finish()
            on_yes()
        elif event.key in ("n", "escape"):
            self.cancel()

    def _start(self, on_cancel: Callable[[], None] | None) -> None:
        if not self.asking:
            focused = self.app.focused
            self._returns_to = focused if focused is not None and focused is not self else None
        self.asking = True
        self._on_cancel = on_cancel
        self._on_yes = self._on_answer = self._on_change = None
        self._complete = None

    def _finish(self) -> None:
        self.can_focus = False
        field = self.query_one(PromptInput)
        field.value = ""
        field.password = False
        field.display = False
        self.query_one(Label).update(plain(""))
        self.asking = False
        self._on_answer = self._on_cancel = self._on_yes = self._on_change = None
        self._complete = None
        returns_to, self._returns_to = self._returns_to, None
        if returns_to is not None and returns_to.is_attached:
            returns_to.focus()


class Candidates(Message):
    """Tab found several completions: the screen shows them."""

    def __init__(self, candidates: Sequence[str]):
        super().__init__()
        self.candidates = list(candidates)


# --- the key bar ----------------------------------------------------------------------------------


KEY_NAMES = {
    "escape": "esc",
    "enter": "enter",
    "slash": "/",
    "question_mark": "?",
    "colon": ":",
    "left_square_bracket": "[",
    "right_square_bracket": "]",
    "shift+tab": "S-tab",
    "ctrl+r": "^r",
    "ctrl+c": "^c",
}


class KeyBar(Static):
    """The keys that work where the focus is, from the bindings the screen shows."""

    DEFAULT_CSS = f"KeyBar {{ height: 1; padding: 0 1; color: {DIM}; background: {BACKGROUND}; }}"

    def on_mount(self) -> None:
        self.screen.bindings_updated_signal.subscribe(self, self._changed)
        self.call_after_refresh(self.refresh_keys)

    def on_unmount(self) -> None:
        self.screen.bindings_updated_signal.unsubscribe(self)

    def _changed(self, _screen: Any) -> None:
        self.refresh_keys()

    def refresh_keys(self) -> None:
        screen = self.screen
        prompting = getattr(screen, "prompt_hints", lambda: None)()
        entries: list[tuple[str, str]] = list(prompting or [])
        if prompting is None:
            enter = getattr(screen, "enter_hint", lambda: None)()
            if enter:
                entries.append(("enter", enter))
            local, everywhere = [], []
            for key, active in screen.active_bindings.items():
                binding = active.binding
                if not binding.show or not active.enabled:
                    continue
                shown = (binding.key_display or KEY_NAMES.get(key, key), binding.description)
                (everywhere if active.node in (screen, self.app) else local).append(shown)
            entries += local + everywhere
        line = Text()
        seen: set[str] = set()
        for key, description in entries:
            if description in seen:
                continue
            seen.add(description)
            if line:
                line.append("  ")
            line.append(key, style=f"bold {ACCENT}")
            line.append(f" {description}", style=DIM)
        self.update(line)


# --- the octopus ----------------------------------------------------------------------------------


class Octopus(Static):
    """The EpicStaff octopus, drawn in half blocks; its left eye blinks."""

    DEFAULT_CSS = f"Octopus {{ width: {octopus.WIDTH}; height: {octopus.HEIGHT}; }}"
    blinking = reactive(False)

    def render(self) -> Text:
        return plain(octopus.lines(left_eye_closed=self.blinking), style=octopus.ACCENT)

    def blink(self) -> None:
        self.blinking = True
        self.set_timer(0.15, self._open)

    def _open(self) -> None:
        self.blinking = False
