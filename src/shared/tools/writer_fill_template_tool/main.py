from epicstaff_common.office import (
    OfficeStorage,
    Placeholders,
    TemplateFiller,
    office_tool,
    remove_element,
)
from epicstaff_common.opendocument import (
    COMMENT,
    COMMENT_END,
    COMMENT_NAME,
    PARAGRAPH_TAGS,
    SEPARATE_TEXTS,
    Package,
    edit_paragraph,
    field_mask,
    headers_and_footers,
    odf_name,
    open_package,
    paragraph_text,
    save_package,
    unused_comment_names,
)

_TABLE = odf_name("table:table")
_ROWS_REPEATED = odf_name("table:number-rows-repeated")
# On an answer to a comment: the name of that comment.
_ANSWERED_COMMENT = odf_name("loext:parent-name")
_ID = "{http://www.w3.org/XML/1998/namespace}id"


class _WriterFiller(TemplateFiller):
    paragraph_tags = PARAGRAPH_TAGS
    row_tag = odf_name("table:table-row")
    skipped_tags = SEPARATE_TEXTS

    def __init__(self, placeholders: Placeholders, package: Package):
        super().__init__(placeholders)
        self._package = package
        self._comment_names = unused_comment_names(package.body)

    def fill(self, element, row_values: dict | None = None) -> None:
        if element.tag == self.row_tag:
            self._make_unique(element)
        super().fill(element, row_values)

    def _make_unique(self, row) -> None:
        """Have a copy of a row stand for one row, and share no id or name with other copies."""
        row.attrib.pop(_ROWS_REPEATED, None)
        for part in row.iter("{*}*"):
            part.attrib.pop(_ID, None)
        new_names: dict[str, str] = {}
        for mark in row.iter(COMMENT, COMMENT_END):
            for attribute in (COMMENT_NAME, _ANSWERED_COMMENT):
                if name := mark.get(attribute):
                    if name not in new_names:
                        new_names[name] = next(self._comment_names)
                    mark.set(attribute, new_names[name])

    def paragraph_text(self, paragraph) -> str:
        return paragraph_text(paragraph)

    def field_mask(self, paragraph) -> list[bool]:
        return field_mask(paragraph)

    def edit_paragraph(self, paragraph, edits: list) -> None:
        edit_paragraph(paragraph, edits)
        self._package.mark_changed(paragraph)

    def remove_row(self, row) -> None:
        self._package.mark_changed(row)
        # A table or a group of rows, such as the header rows, isn't valid without rows.
        emptied = row
        while emptied.tag != _TABLE:
            parent = emptied.getparent()
            remove_element(emptied)
            if next(parent.iter(self.row_tag), None) is not None:
                return
            emptied = parent
        remove_element(emptied)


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
    storage.check_template_paths(template_path, output_path, ".odt", overwrite=overwrite)
    package = open_package(storage, template_path)
    filler = _WriterFiller(placeholders, package)
    for root in (package.body, *headers_and_footers(package)):
        filler.fill(root)
    placeholders.require_some(template_path)
    save_package(storage, output_path, package)

    return (
        f"Filled '{template_path}' and saved the result to '{output_path}'.{placeholders.report()}"
    )
