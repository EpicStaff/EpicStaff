from copy import deepcopy

from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.run import Run
from epicstaff_common.office import (
    OfficeStorage,
    OfficeToolError,
    check_extension,
    clean_text,
    find_text,
    office_tool,
    open_document,
    paragraphs,
    save_document,
    text_pieces,
)


def _start_run_at(paragraph, position: int) -> None:
    """Split the run that holds the character at `position`, so a run starts there."""
    piece_start = 0
    for element, text in text_pieces(paragraph):
        piece_end = piece_start + len(text)
        if piece_start <= position < piece_end:
            break
        piece_start = piece_end
    else:
        return

    if position > piece_start:
        second = deepcopy(element)
        element.text, second.text = text[: position - piece_start], text[position - piece_start :]
        for part in (element, second):
            part.set(qn("xml:space"), "preserve")
        element.addnext(second)
        element = second

    run = element.getparent()
    if all(sibling.tag == qn("w:rPr") for sibling in element.itersiblings(preceding=True)):
        return
    new_run = OxmlElement("w:r")
    if run.rPr is not None:
        new_run.append(deepcopy(run.rPr))
    # In the document first: lxml takes (elements)² steps to move them to a run outside it.
    run.addnext(new_run)
    new_run.extend([element, *element.itersiblings()])


def _runs_of(paragraph, start: int, end: int) -> list:
    """Return the runs that hold exactly the characters from `start` to `end`."""
    _start_run_at(paragraph, start)
    _start_run_at(paragraph, end)
    runs = []
    position = 0
    for element, text in text_pieces(paragraph):
        if text and start <= position < end:
            runs.append(element.getparent())
        position += len(text)
    return runs


@office_tool
def main(file_path: str, text: str, comment: str, author: str = "EpicStaff agent") -> str:
    check_extension(file_path, ".docx")
    text, comment, author = clean_text(text), clean_text(comment).strip(), clean_text(author)
    if not text:
        raise OfficeToolError("text is empty. Pass the exact text to comment on.")
    if not comment:
        raise OfficeToolError("comment is empty.")

    storage = OfficeStorage()
    document = open_document(storage, file_path)
    matches = find_text(paragraphs(document.element.body), text, argument="text", path=file_path)
    if len(matches) > 1:
        raise OfficeToolError(
            f"text found {len(matches)} times in '{file_path}', it must be unique. "
            "Add more surrounding text."
        )

    runs = [Run(element, document) for element in _runs_of(*matches[0])]
    initials = "".join(word[0] for word in author.split())
    document.add_comment(runs, text=comment, author=author, initials=initials)
    save_document(storage, file_path, document)
    return f"Added a comment by {author} to '{file_path}'."
