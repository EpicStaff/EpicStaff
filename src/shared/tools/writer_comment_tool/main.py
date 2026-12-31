from datetime import UTC, datetime

from epicstaff_common.office import (
    OfficeStorage,
    OfficeToolError,
    check_extension,
    clean_text,
    office_tool,
)
from epicstaff_common.opendocument import (
    COMMENT,
    COMMENT_END,
    COMMENT_NAME,
    TextPiece,
    find_text,
    odf_name,
    open_package,
    paragraphs,
    save_package,
    store_text,
    text_pieces,
    unused_comment_names,
)


def _put_around(paragraph, start: int, end: int, before, after) -> None:
    """Put one element in front of the text from `start` to `end`, and one behind it.

    An element that would be inside a field goes next to it: LibreOffice drops what is inside.
    """
    pieces = text_pieces(paragraph)
    first_field = last_field = None
    contents = []
    piece_start = 0
    for piece in pieces:
        piece_end = piece_start + len(piece.text)
        content = []
        position = piece_start
        if piece_start <= start < piece_end:
            first_field = piece.field_element
            if first_field is None:
                content += [piece.text[: start - piece_start], before]
                position = start
        if piece_start < end <= piece_end:
            last_field = piece.field_element
            if last_field is None:
                content += [piece.text[position - piece_start : end - piece_start], after]
                position = end
        content.append(piece.text[position - piece_start :])
        contents.append(content)
        piece_start = piece_end
    store_text(pieces, contents)
    if first_field is not None:
        first_field.addprevious(before)
    if last_field is not None:
        # lxml adds an element behind the text that follows the field, so that text moves too.
        after.tail, last_field.tail = last_field.tail, None
        last_field.addnext(after)


def _new_comment(body, author: str, comment: str) -> tuple:
    """Return the two elements that mark the start and the end of a commented text."""
    name = next(unused_comment_names(body))
    start = body.makeelement(COMMENT, {COMMENT_NAME: name})
    for tag, text in (
        ("dc:creator", author),
        ("dc:date", datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")),
        ("meta:creator-initials", "".join(word[0] for word in author.split())),
    ):
        element = start.makeelement(odf_name(tag))
        element.text = text
        start.append(element)
    for line in comment.split("\n"):
        paragraph = start.makeelement(odf_name("text:p"))
        store_text([TextPiece(paragraph, "text")], [[line]])
        start.append(paragraph)
    return start, body.makeelement(COMMENT_END, {COMMENT_NAME: name})


@office_tool
def main(file_path: str, text: str, comment: str, author: str = "EpicStaff agent") -> str:
    check_extension(file_path, ".odt")
    text, comment, author = clean_text(text), clean_text(comment).strip(), clean_text(author)
    if not text:
        raise OfficeToolError("text is empty. Pass the exact text to comment on.")
    if not comment:
        raise OfficeToolError("comment is empty.")

    storage = OfficeStorage()
    package = open_package(storage, file_path)
    matches = find_text(paragraphs(package.body), text, argument="text", path=file_path)
    if len(matches) > 1:
        raise OfficeToolError(
            f"text found {len(matches)} times in '{file_path}', it must be unique. "
            "Add more surrounding text."
        )

    paragraph, start, end = matches[0]
    _put_around(paragraph, start, end, *_new_comment(package.body, author, comment))
    package.mark_changed(paragraph)
    save_package(storage, file_path, package)
    return f"Added a comment by {author} to '{file_path}'."
