"""The terminal UI's building blocks: a form made from a command's arguments, a path field that
completes, and the view of a command's result.

The rule for every widget of the UI: a string is never handed to a widget as it is. Textual
reads a plain `str` as markup in a table's headers and cells, a button's, checkbox's or option's
label and a select's prompts, and markup can style or hide text and attach actions run on a
click (`[@click=...]`). So every text a widget shows goes through `plain`, which makes a
`rich.text.Text` that is only ever shown as written, and `notify` is called with
`markup=False`. Text from a package, a file or a market has also passed `presenting.text` (or
`shown_text`), which drops control and bidirectional characters.
"""

import os
from collections.abc import Sequence
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.suggester import Suggester
from textual.widgets import Checkbox, DataTable, Input, Label, Select, SelectionList, Static

from epicstaff_plugin.cli.invoke import CommandResult
from epicstaff_plugin.cli.prompts import complete_path
from epicstaff_plugin.tui import presenting
from epicstaff_plugin.tui.catalog import CHOICE, FLAG, NUMBER, Argument
from epicstaff_plugin.tui.engine import FormField


class PathSuggester(Suggester):
    """Offers the first file or folder that starts with what was typed; the right arrow takes
    it. The same completion as Tab at the command line's prompts."""

    def __init__(self) -> None:
        super().__init__(use_cache=False, case_sensitive=True)

    async def get_suggestion(self, value: str) -> str | None:
        if not value:
            return None
        return complete_path(value, 0)


def plain(lines: str | Sequence[str], style: str = "") -> Text:
    """Lines as text that is never read as markup: what every widget is given instead of a
    `str`."""
    return Text(lines if isinstance(lines, str) else "\n".join(lines), style=style)


class ArgumentForm(Vertical):
    """One field per value a person fills in, made from the argument's kind."""

    DEFAULT_CSS = """
    ArgumentForm { height: auto; }
    ArgumentForm .field-label { margin-top: 1; text-style: bold; }
    ArgumentForm .field-help { color: $text-muted; }
    ArgumentForm Input, ArgumentForm Select, ArgumentForm SelectionList { width: 100%; }
    ArgumentForm SelectionList { height: auto; max-height: 10; }
    """

    def __init__(self, fields: Sequence[FormField], *, id: str | None = None):
        super().__init__(id=id)
        self._form_fields = list(fields)

    def compose(self) -> ComposeResult:
        for index, form_field in enumerate(self._form_fields):
            argument = form_field.argument
            label = form_field.label + ("" if argument.required else " (optional)")
            if argument.kind != FLAG:
                yield Label(plain(label), classes="field-label")
            yield _field_widget(form_field, f"field-{index}", label)
            if argument.help:
                yield Label(plain(argument.help), classes="field-help")

    def values(self) -> dict[str, Any]:
        """The values as the command line gives them: paths with `~` expanded."""
        values: dict[str, Any] = {}
        for index, form_field in enumerate(self._form_fields):
            widget = self.query_one(f"#field-{index}")
            values[form_field.argument.name] = _value_of(widget, form_field.argument)
        return values

    def clear_secrets(self) -> None:
        """Empty every masked field once its value has been used."""
        for index, form_field in enumerate(self._form_fields):
            if form_field.argument.secret:
                self.query_one(f"#field-{index}", Input).value = ""


def _field_widget(form_field: FormField, widget_id: str, label: str) -> Any:
    argument, value = form_field.argument, form_field.value
    if argument.kind == FLAG:
        return Checkbox(plain(label), value=bool(value), id=widget_id)
    if argument.choices is not None and argument.multiple:
        chosen = set(value or [])
        return SelectionList[str](
            *((plain(choice), choice, choice in chosen) for choice in argument.choices),
            id=widget_id,
        )
    if argument.choices is not None or argument.kind == CHOICE:
        options = [(plain(choice), choice) for choice in argument.choices or ()]
        initial = value if value in (argument.choices or ()) else Select.NULL
        return Select[str](
            options,
            value=initial,
            allow_blank=not argument.required or initial is Select.NULL,
            id=widget_id,
        )
    text = "" if value is None else str(value[0] if isinstance(value, list) and value else value)
    if argument.secret:
        return Input(text, password=True, id=widget_id)
    if argument.is_path:
        return Input(text, suggester=PathSuggester(), id=widget_id)
    if argument.kind == NUMBER:
        return Input(text, type="integer", id=widget_id)
    return Input(text, id=widget_id)


def _value_of(widget: Any, argument: Argument) -> Any:
    if isinstance(widget, Checkbox):
        return widget.value
    if isinstance(widget, SelectionList):
        return list(widget.selected)
    if isinstance(widget, Select):
        return None if widget.value is Select.NULL else widget.value
    text = widget.value if argument.secret else widget.value.strip()
    if not text:
        return None
    if argument.is_path:
        text = os.path.expanduser(text)
    if argument.multiple:
        return [text]
    return text


class ResultView(Vertical):
    """A command's result: its data as lines, a list as a table to choose from, or why it
    failed."""

    DEFAULT_CSS = """
    ResultView { height: auto; }
    ResultView .result-failure { color: $error; }
    ResultView .result-warning { color: $warning; }
    ResultView .result-ok { color: $success; }
    ResultView DataTable { height: auto; max-height: 16; }
    """

    class Chosen(Message):
        """The person chose a row of the table."""

        def __init__(self, view: "ResultView", row: dict[str, Any]):
            self.view = view
            self.row = row
            super().__init__()

        @property
        def control(self) -> "ResultView":
            return self.view

    def __init__(self, *, id: str | None = None):
        super().__init__(id=id)
        self._result_rows: list[dict[str, Any]] = []

    def show(
        self,
        result: CommandResult | None,
        *,
        heading: str = "",
        rows: Sequence[dict[str, Any]] = (),
        columns: Sequence[str] = (),
    ) -> None:
        self.remove_children()
        self._result_rows = list(rows)
        if result is None:
            return
        widgets: list[Any] = []
        if heading:
            widgets.append(Static(plain(heading), classes="result-heading"))
        if not result.ok:
            widgets.append(
                Static(plain(presenting.failure_lines(result)), classes="result-failure")
            )
        else:
            pending = presenting.pending_action_line(result.data)
            if pending is not None:
                widgets.append(Static(plain(pending), classes="result-warning"))
            warnings = presenting.warning_lines(result.data)
            if warnings:
                widgets.append(Static(plain(warnings), classes="result-warning"))
            if rows or (columns and not rows):
                widgets.append(self._table(columns))
            else:
                widgets.append(Static(plain(presenting.data_lines(result.data))))
        self.mount_all(widgets)

    def _table(self, columns: Sequence[str]) -> Any:
        if not self._result_rows:
            return Static(plain("(none)"))
        table: DataTable[Text] = DataTable(cursor_type="row", zebra_stripes=True)
        headers, cells = presenting.table(self._result_rows, columns)
        table.add_columns(*(plain(header) for header in headers))
        for index, row in enumerate(cells):
            table.add_row(*(plain(cell) for cell in row), key=str(index))
        return table

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        index = int(event.row_key.value or 0)
        if 0 <= index < len(self._result_rows):
            self.post_message(self.Chosen(self, self._result_rows[index]))
