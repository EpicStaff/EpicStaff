from itertools import groupby

from epicstaff_common.office import (
    OfficeStorage,
    OfficeToolError,
    check_extension,
    clean_text,
    matches_to_replace,
    office_tool,
)
from epicstaff_common.opendocument import (
    edit_paragraph,
    field_mask,
    find_text,
    headers_and_footers,
    open_package,
    paragraphs,
    save_package,
)


@office_tool
def main(file_path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
    check_extension(file_path, ".odt")
    old_text, new_text = clean_text(old_text), clean_text(new_text)
    if not old_text:
        raise OfficeToolError("old_text is empty. Pass the exact text to replace.")
    if old_text == new_text:
        raise OfficeToolError("old_text and new_text are identical, so there is nothing to change.")

    storage = OfficeStorage()
    package = open_package(storage, file_path)
    roots = [package.body, *headers_and_footers(package)]
    searched = (paragraph for root in roots for paragraph in paragraphs(root))
    found = find_text(searched, old_text, argument="old_text", path=file_path)
    matches = matches_to_replace(
        found, field_mask, replace_all=replace_all, path=file_path, program="LibreOffice"
    )

    for paragraph, group in groupby(matches, key=lambda match: match[0]):
        edit_paragraph(paragraph, [(start, end, new_text) for _, start, end in group])
        package.mark_changed(paragraph)
    save_package(storage, file_path, package)
    answer = f"Replaced {len(matches)} occurrence(s) of old_text in '{file_path}'."
    if len(matches) < len(found):
        answer += (
            f" {len(found) - len(matches)} more in fields, such as a table of contents, stay as "
            "they are until LibreOffice updates the fields."
        )
    return answer
