from copy import deepcopy

from epicstaff_common.office import (
    OfficeStorage,
    OfficeToolError,
    Placeholders,
    as_text,
    edit_paragraph,
    field_mask,
    field_results,
    headers_and_footers,
    is_cell_value,
    office_tool,
    open_document,
    paragraph_text,
    placeholder_names,
    save_document,
    word_tag,
)

_PARAGRAPH = word_tag("p")
_ROW = word_tag("tr")
_TABLE = word_tag("tbl")


def _rows_by_table(tables: list[dict] | None) -> dict[str, list[dict[str, object]]]:
    """Return each table's rows as {"items.title": value}, by table name."""
    rows_by_table = {}
    for table in tables or []:
        if not (
            isinstance(table, dict)
            and isinstance(table.get("name"), str)
            and isinstance(table.get("columns"), list)
            and isinstance(table.get("rows"), list)
        ):
            raise OfficeToolError(
                'tables must be a list like [{"name": "items", "columns": ["title", "price"], '
                '"rows": [["Desk", "100"]]}].'
            )
        name, columns = table["name"], table["columns"]
        for number, row in enumerate(table["rows"], start=1):
            if not isinstance(row, list) or not all(map(is_cell_value, row)):
                raise OfficeToolError(
                    f"Row {number} of table '{name}' must be a list with one text, finite number or "
                    "boolean for each of the columns."
                )
            if len(row) != len(columns):
                raise OfficeToolError(
                    f"Row {number} of table '{name}' has {len(row)} values for "
                    f"{len(columns)} columns."
                )
        placeholders = [f"{name}.{column}" for column in columns]
        rows_by_table[name] = [dict(zip(placeholders, row, strict=True)) for row in table["rows"]]
    return rows_by_table


class _Filler:
    """Fills a document in one pass, so a value is never read as a placeholder itself."""

    def __init__(self, placeholders: Placeholders, rows_by_table: dict[str, list[dict]]):
        self._placeholders = placeholders
        self._rows_by_table = rows_by_table
        self._field_results: set = set()

    def fill(self, root, row_values: dict | None = None) -> None:
        """Fill everything in `root`, repeating the table rows that ask for it."""
        self._field_results |= field_results(root)
        self._fill_children(root, row_values)

    def _fill_children(self, element, row_values: dict | None) -> None:
        following = element[0] if len(element) else None
        # Not a list of the children: in a big document that takes more memory than the XML.
        while (child := following) is not None:
            following = child.getnext()
            if child.tag == _ROW and (table_name := self._repeated_table(child)):
                self._repeat_row(child, self._rows_by_table[table_name], row_values or {})
                continue
            if child.tag == _PARAGRAPH:
                self._fill_paragraph(child, row_values)
            # A paragraph can hold text boxes, with paragraphs of their own.
            self._fill_children(child, row_values)

    def _fill_paragraph(self, paragraph, row_values: dict | None) -> None:
        text = paragraph_text(paragraph)
        matches = self._placeholders.match(text, row_values)
        if not matches:
            return
        is_in_field = field_mask(paragraph, self._field_results)
        edits = []
        for start, end, value in matches:
            if any(is_in_field[start:end]):
                # Word would put the old text back when it updates the field.
                self._placeholders.leave_unfilled(text[start:end])
            else:
                edits.append((start, end, as_text(value)))
        edit_paragraph(paragraph, edits)

    def _repeated_table(self, row) -> str | None:
        for paragraph in row.iter(_PARAGRAPH):
            # A row of a table inside this row repeats on its own.
            if next(paragraph.iterancestors(_ROW)) is not row:
                continue
            for name in placeholder_names(paragraph_text(paragraph)):
                table_name = name.partition(".")[0]
                if "." in name and table_name in self._rows_by_table:
                    return table_name
        return None

    def _repeat_row(self, row, items: list[dict], row_values: dict) -> None:
        for item in items:
            copy = deepcopy(row)
            row.addprevious(copy)
            self.fill(copy, {**row_values, **item})
        if not items:
            for paragraph in row.iter(_PARAGRAPH):
                self._placeholders.mark_removed(paragraph_text(paragraph))

        parent = row.getparent()
        parent.remove(row)
        # Word can't open a table without rows.
        if parent.tag == _TABLE and next(parent.iter(_ROW), None) is None:
            parent.getparent().remove(parent)


@office_tool
def main(
    template_path: str,
    output_path: str,
    values: list,
    tables: list | None = None,
    overwrite: bool = False,
) -> str:
    placeholders = Placeholders(values)
    rows_by_table = _rows_by_table(tables)

    storage = OfficeStorage()
    storage.check_template_paths(template_path, output_path, ".docx", overwrite=overwrite)
    document = open_document(storage, template_path)
    filler = _Filler(placeholders, rows_by_table)
    for root in (document.element.body, *headers_and_footers(document)):
        filler.fill(root)
    placeholders.require_some(template_path)
    save_document(storage, output_path, document)

    column_names = [
        f"{table['name']}.{column}" for table in tables or [] for column in table["columns"]
    ]
    return (
        f"Filled '{template_path}' and saved the result to '{output_path}'."
        f"{placeholders.report(column_names)}"
    )
