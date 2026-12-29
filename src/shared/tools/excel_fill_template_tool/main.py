from epicstaff_common.office import (
    EditableWorkbook,
    OfficeStorage,
    Placeholders,
    as_text,
    edit_pieces,
    filled_cells,
    formula_notice,
    office_tool,
    set_cell,
)
from openpyxl.cell.rich_text import CellRichText, TextBlock


def _inline_text(value: object) -> str:
    # The ' that forces text in a whole cell has no meaning inside a longer one.
    return as_text(value).removeprefix("'")


def _fill_cell(cell, placeholders: Placeholders) -> None:
    if cell.data_type == "f":
        # An array formula is an object with the formula in `text`; a data table has none.
        formula = getattr(cell.value, "text", cell.value)
        if isinstance(formula, str):
            placeholders.leave_unfilled(formula)
        return
    if not isinstance(cell.value, str | CellRichText):
        return

    text = str(cell.value)
    matches = placeholders.match(text)
    if not matches:
        return
    start, end, value = matches[0]
    if text[start:end] == text.strip():
        set_cell(cell, value, allow_formula=False)
        return

    edits = [(start, end, _inline_text(value)) for start, end, value in matches]
    pieces = cell.value if isinstance(cell.value, CellRichText) else [text]
    filled_pieces = edit_pieces([str(piece) for piece in pieces], edits)
    # The ' keeps a number, a date or a formula made of several values as text.
    set_cell(cell, f"'{''.join(filled_pieces)}", allow_formula=False)
    if isinstance(pieces, CellRichText):
        cell.value = CellRichText(
            [
                TextBlock(old.font, new) if isinstance(old, TextBlock) else new
                for old, new in zip(pieces, filled_pieces, strict=True)
                if new
            ]
        )


@office_tool
def main(template_path: str, output_path: str, values: list, overwrite: bool = False) -> str:
    placeholders = Placeholders(values)
    storage = OfficeStorage()
    storage.check_template_paths(template_path, output_path, ".xlsx", overwrite=overwrite)
    template = EditableWorkbook(storage, template_path)
    for sheet in template.workbook.worksheets:
        for cell in filled_cells(sheet):
            _fill_cell(cell, placeholders)
    placeholders.require_some(template_path)
    content = template.to_bytes()
    notice = formula_notice(template.workbook)
    storage.write(output_path, content)
    return (
        f"Filled '{template_path}' and saved the result to '{output_path}'."
        f"{placeholders.report()}{notice}"
    )
