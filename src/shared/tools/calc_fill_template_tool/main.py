from epicstaff_common.office import (
    OfficeStorage,
    Placeholders,
    as_text,
    cell_input,
    edit_pieces,
    office_tool,
)
from epicstaff_common.opendocument import (
    odf_name,
    open_package,
    save_package,
    store_text,
    text_pieces,
)
from epicstaff_common.opendocument_cells import (
    FORMULA,
    PARAGRAPH,
    Run,
    Sheet,
    Spreadsheet,
    cell_value,
)


def _inline_text(value: object) -> str:
    # The ' that forces text in a whole cell has no meaning inside a longer one.
    return as_text(value).removeprefix("'")


def _fill_cell(sheet: Sheet, row: Run, cell: Run, placeholders: Placeholders) -> None:
    element = cell.element
    if FORMULA in element.attrib:
        placeholders.leave_unfilled(element.get(FORMULA))
        return
    text = cell_value(element)
    if not isinstance(text, str) or "{{" not in text:
        return
    for paragraph in element.iterchildren(PARAGRAPH):
        pieces = text_pieces(paragraph, collapses=False)
        line = "".join(piece.text for piece in pieces)
        matches = placeholders.match(line)
        if not matches:
            continue
        start, end, value = matches[0]
        if line[start:end] == text.strip():
            new = cell_input(value, allow_formula=False)
            sheet.write(row.element, element, cell.first, new)
            return
        edits = [(start, end, _inline_text(value)) for start, end, value in matches]
        edited = edit_pieces([piece.text for piece in pieces], edits)
        store_text(pieces, [[text] for text in edited])
        # It would win over the text.
        element.attrib.pop(odf_name("office:string-value"), None)


@office_tool
def main(template_path: str, output_path: str, values: list, overwrite: bool = False) -> str:
    placeholders = Placeholders(values)
    storage = OfficeStorage()
    storage.check_template_paths(template_path, output_path, ".ods", overwrite=overwrite)
    template = open_package(storage, template_path)
    spreadsheet = Spreadsheet(template)
    for sheet in spreadsheet.sheets:
        for row, cell in sheet.cells():
            _fill_cell(sheet, row, cell, placeholders)
    placeholders.require_some(template_path)
    formula_notice = spreadsheet.finish()
    save_package(storage, output_path, template)
    return (
        f"Filled '{template_path}' and saved the result to '{output_path}'."
        f"{placeholders.report()}{formula_notice}"
    )
