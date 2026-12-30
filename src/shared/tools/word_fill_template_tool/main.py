from epicstaff_common.office import (
    OfficeStorage,
    Placeholders,
    TemplateFiller,
    edit_paragraph,
    field_mask,
    field_results,
    headers_and_footers,
    office_tool,
    open_document,
    paragraph_text,
    remove_element,
    save_document,
    word_tag,
)


class _WordFiller(TemplateFiller):
    paragraph_tags = (word_tag("p"),)
    row_tag = word_tag("tr")

    def __init__(self, placeholders: Placeholders):
        super().__init__(placeholders)
        self._field_results: set = set()

    def fill(self, element, row_values: dict | None = None) -> None:
        self._field_results |= field_results(element)
        super().fill(element, row_values)

    def paragraph_text(self, paragraph) -> str:
        return paragraph_text(paragraph)

    def field_mask(self, paragraph) -> list[bool]:
        return field_mask(paragraph, self._field_results)

    def edit_paragraph(self, paragraph, edits: list) -> None:
        edit_paragraph(paragraph, edits)

    def remove_row(self, row) -> None:
        parent = row.getparent()
        remove_element(row)
        # Word can't open a table without rows.
        if parent.tag == word_tag("tbl") and next(parent.iter(self.row_tag), None) is None:
            remove_element(parent)


@office_tool
def main(
    template_path: str,
    output_path: str,
    values: list,
    tables: list | None = None,
    overwrite: bool = False,
) -> str:
    placeholders = Placeholders(values, tables)
    storage = OfficeStorage()
    storage.check_template_paths(template_path, output_path, ".docx", overwrite=overwrite)
    document = open_document(storage, template_path)
    filler = _WordFiller(placeholders)
    for root in (document.element.body, *headers_and_footers(document)):
        filler.fill(root)
    placeholders.require_some(template_path)
    save_document(storage, output_path, document)

    return (
        f"Filled '{template_path}' and saved the result to '{output_path}'.{placeholders.report()}"
    )
