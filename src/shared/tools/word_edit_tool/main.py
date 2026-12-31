from itertools import groupby

from epicstaff_common.office import (
    OfficeStorage,
    OfficeToolError,
    check_extension,
    clean_text,
    edit_paragraph,
    field_mask,
    field_results,
    find_text,
    headers_and_footers,
    office_tool,
    open_document,
    paragraphs,
    save_document,
)

_MAX_REPLACEMENTS = 10_000


def _outside_fields(matches: list[tuple], results: set) -> list[tuple]:
    """Leave out the matches that touch text a field fills in."""
    if not results:
        return matches
    outside = []
    for paragraph, group in groupby(matches, key=lambda match: match[0]):
        is_in_field = field_mask(paragraph, results)
        outside += [match for match in group if not any(is_in_field[match[1] : match[2]])]
    return outside


@office_tool
def main(file_path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
    check_extension(file_path, ".docx")
    old_text, new_text = clean_text(old_text), clean_text(new_text)
    if not old_text:
        raise OfficeToolError("old_text is empty. Pass the exact text to replace.")
    if old_text == new_text:
        raise OfficeToolError("old_text and new_text are identical, so there is nothing to change.")

    storage = OfficeStorage()
    document = open_document(storage, file_path)
    roots = [document.element.body, *headers_and_footers(document)]
    searched = (paragraph for root in roots for paragraph in paragraphs(root))
    found = find_text(searched, old_text, argument="old_text", path=file_path)
    matches = _outside_fields(found, set().union(*map(field_results, roots)))
    if not matches:
        raise OfficeToolError(
            f"old_text is part of a field in '{file_path}', such as a page number, a date or a "
            "table of contents. Word fills in that text itself, so nothing was changed."
        )
    if len(matches) > 1 and not replace_all:
        raise OfficeToolError(
            f"old_text found {len(matches)} times in '{file_path}', it must be unique. Add more "
            "surrounding text, or pass replace_all=true to replace every occurrence."
        )
    if len(matches) > _MAX_REPLACEMENTS:
        raise OfficeToolError(
            f"old_text found {len(matches)} times in '{file_path}'. One call can replace at most "
            "10,000. Nothing was changed. Use a longer old_text."
        )

    for paragraph, group in groupby(matches, key=lambda match: match[0]):
        edit_paragraph(paragraph, [(start, end, new_text) for _, start, end in group])
    save_document(storage, file_path, document)
    answer = f"Replaced {len(matches)} occurrence(s) of old_text in '{file_path}'."
    if len(matches) < len(found):
        answer += (
            f" {len(found) - len(matches)} more in fields, such as a table of contents, stay as "
            "they are until Word updates the fields."
        )
    return answer
