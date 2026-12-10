"""The terminal UI's building blocks, all text: a table of rows, a scrolling text pane, tabs, the
key bar with the last message, and the octopus. Questions are asked in popups (`popup`).

The rule for every widget of the UI: a string is never handed to a widget as it is. Textual
reads a plain `str` as markup in a label, an option, a border title and a table cell, and markup
can style or hide text and attach actions run on a click (`[@click=...]`). So every text a widget
shows goes through `plain`, which makes a `rich.text.Text` that is only ever shown as written, and
`notify` is never used. Text from a package, a file or a market has also passed `presenting.text`
(or `shown_text`), which drops control and bidirectional characters.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.reactive import reactive
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from epicstaff_store.tui import octopus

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
        # ← → switch tabs: a pane wider than the screen scrolls with shift.
        Binding("shift+left", "scroll_left", "Left", show=False),
        Binding("shift+right", "scroll_right", "Right", show=False),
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
    """The keys that work where the focus is, from the bindings the screen shows, and on the
    right the last message (what runs, what was done, what failed). A popup shows its own keys
    over this line while it is open."""

    DEFAULT_CSS = f"KeyBar {{ height: 1; padding: 0 1; color: {DIM}; background: {BACKGROUND}; }}"

    def __init__(self, *, id: str | None = None):
        super().__init__(id=id)
        self._keys = Text()
        self._others = Text()
        self._kept = Text()
        self._message = Text()

    @property
    def message(self) -> str:
        return self._message.plain

    @property
    def keys(self) -> str:
        return self._keys.plain

    def on_mount(self) -> None:
        self.screen.bindings_updated_signal.subscribe(self, self._changed)
        self.call_after_refresh(self.refresh_keys)

    def on_unmount(self) -> None:
        self.screen.bindings_updated_signal.unsubscribe(self)

    def on_resize(self, _event: Any) -> None:
        self._draw()

    def _changed(self, _screen: Any) -> None:
        self.refresh_keys()

    def say(self, text: str, style: str = DIM) -> None:
        self._message = plain(text, style=style)
        self._draw()

    @property
    def said(self) -> Text:
        """The message shown now, with its style, to show again later (`say_again`)."""
        return self._message.copy()

    def say_again(self, message: Text) -> None:
        self._message = message.copy()
        self._draw()

    def refresh_keys(self) -> None:
        screen = self.screen
        entries: list[tuple[str, str]] = []
        enter = getattr(screen, "enter_hint", lambda: None)()
        if enter:
            entries.append(("enter", enter))
        local, everywhere = [], []
        for key, active in screen.active_bindings.items():
            binding = active.binding
            if not binding.show or not active.enabled:
                continue
            describe = getattr(active.node, "binding_description", None)
            description = (describe(binding.action) if describe else None) or (binding.description)
            shown = (binding.key_display or KEY_NAMES.get(key, key), description)
            (everywhere if active.node in (screen, self.app) else local).append(shown)
        entries += local + everywhere
        unique: dict[str, str] = {}
        for key, description in entries:
            unique.setdefault(description, key)
        shown = [(key, description) for description, key in unique.items()]
        self._keys = _key_line(shown)
        self._others = _key_line([entry for entry in shown if entry[1] not in ALWAYS_SHOWN])
        self._kept = _key_line([entry for entry in shown if entry[1] in ALWAYS_SHOWN])
        self._draw()

    def _draw(self) -> None:
        """The keys and the message. When they do not fit, the other keys are cut short with …,
        then the message; help and quit stay."""
        width = self.content_size.width
        if not self._message.plain or width <= 0:
            self.update(self._keys)
            return
        kept = self._kept.cell_len
        message = self._message.copy()
        message.truncate(max(width - kept - 2, 0), overflow="ellipsis")
        room = width - message.cell_len - 2
        if self._keys.cell_len <= room:
            keys = self._keys.copy()
        else:
            others = self._others.copy()
            others.truncate(max(room - kept - 2, 0), overflow="ellipsis")
            keys = Text.assemble(others, "  ", self._kept) if others.plain else self._kept.copy()
        keys.truncate(room, overflow="ellipsis", pad=True)
        self.update(Text.assemble(keys, "  ", message))


ALWAYS_SHOWN = frozenset({"help", "quit"})
"""The keys the key bar never drops for a message."""


def _key_line(entries: Sequence[tuple[str, str]]) -> Text:
    line = Text()
    for key, description in entries:
        if line:
            line.append("  ")
        line.append(key, style=f"bold {ACCENT}")
        line.append(f" {description}", style=DIM)
    return line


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
