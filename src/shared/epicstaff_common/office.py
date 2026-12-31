"""What the built-in Office tools share: limits, storage, text and placeholders, and the
formats of Word and Excel. The LibreOffice formats are in opendocument.py.

python-docx and openpyxl are imported inside the functions that need them: this package
is installed into every sandbox environment, and most of those have neither library.
"""

import functools
import inspect
import io
import math
import posixpath
import re
import signal
import time
import warnings
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime
from itertools import groupby
from typing import NamedTuple

_MAX_ANSWER_CHARACTERS = 30_000
# What a tool shows of a file: this leaves room for its hint on how to read on.
MAX_CONTENT_CHARACTERS = 29_500

_MAX_STORED_BYTES = 10 * 1024 * 1024
_MAX_UNPACKED_BYTES = 50 * 1024 * 1024
_MAX_XML_BYTES = 20 * 1024 * 1024
_MAX_XML_ELEMENTS = 1_000_000
# Elements x namespace declarations of one part: what copying a row can take, in one call
# that the time limit can't stop.
_MAX_COPY_STEPS = 200_000_000
_MAX_MEMORY_BYTES = 700 * 1024 * 1024
_MAX_CPU_SECONDS = 60
_CHUNK_BYTES = 64 * 1024

# How an XML document can start, in any encoding the parsers know. The libraries pick parts by
# content type and relationships, so XML can hide under any name, such as image1.png.
_XML_START = re.compile(rb"\x00{0,3}(?:[\s<]|\xef\xbb\xbf|\xfe\xff|\xff\xfe)")
# Declarations that let a small XML part grow while it is parsed. Office never writes them.
_XML_GROWTH = re.compile(rb"<!(?:ENTITY|ATTLIST)")
# Not a bare xmlns: the names of the OpenDocument namespaces hold that word too.
_NAMESPACE = re.compile(rb"\sxmlns")
# A declaration, without its zero bytes, that names an encoding where ASCII bytes can mean
# something else, such as UTF-7: text can hide there from the checks of the bytes.
_OTHER_ENCODING = re.compile(
    rb"(?:\xef\xbb\xbf|\xfe\xff|\xff\xfe)?<\?xml\s"
    rb"(?!(?:(?!encoding)[^>])*(?:encoding\s*=\s*[\"']"
    rb"(?:utf-?8|utf-?16(?:[lb]e)?|us-ascii|iso-8859-\d+|windows-125\d)[\"'][^>]*)?\?>)",
    re.IGNORECASE,
)

# What the user has to convert first, by the format a tool works with.
_CONVERTIBLE_EXTENSIONS = {
    ".docx": (".doc", ".docm", ".dotx"),
    ".xlsx": (".xls", ".xlsm", ".xlsb", ".xltx"),
    ".odt": (".ott", ".fodt", ".sxw", ".docx", ".doc"),
    ".ods": (".ots", ".fods", ".sxc", ".xlsx", ".xls"),
}
# The tools a refusal sends the agent to when the file is of another kind.
_TOOLS_BY_EXTENSION = {".docx": "Word", ".xlsx": "Excel", ".odt": "Writer", ".ods": "Calc"}

# Characters XML can't hold. Office files are XML, so the libraries refuse them.
_UNSTORABLE_CHARACTERS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")

Edit = tuple[int, int, str]


class OfficeToolError(Exception):
    """A refusal written for the agent; `office_tool` returns its text as the result."""


class _TookTooLong(BaseException):
    """Not an `Exception`, so that nothing on its way up takes it for a damaged file."""


def office_tool(main: Callable[..., str]) -> Callable[..., str]:
    """Return a refusal as text, limit memory, time and answer, and keep stderr empty.

    The agent treats any stderr output as a failed call, and python-docx and openpyxl
    warn about files that work fine. An argument passed as null counts as not passed, and
    a model may send the whole number 5 as 5.0, or true as "true".
    """
    parameters = inspect.signature(main).parameters
    required = [name for name in parameters if parameters[name].default is inspect.Parameter.empty]
    # An annotation is a text in a tool with `from __future__ import annotations`.
    boolean_types = (bool, bool | None, "bool", "bool | None")
    booleans = [name for name in parameters if parameters[name].annotation in boolean_types]

    @functools.wraps(main)
    def run(**arguments) -> str:
        arguments = {
            name: int(value) if isinstance(value, float) and value.is_integer() else value
            for name, value in arguments.items()
            if value is not None
        }
        unknown = [name for name in arguments if name not in parameters]
        if unknown:
            return (
                f"Nothing was done: this tool has no argument {', '.join(unknown)}. "
                f"Its arguments: {', '.join(parameters)}."
            )
        for name in booleans:
            value = arguments.pop(name, "")
            if isinstance(value, str):
                value = value.strip().lower()
            if value in ("true", 1):
                arguments[name] = True
            elif value in ("false", 0):
                arguments[name] = False
            elif value != "":
                return f"Nothing was written: {name} must be true or false."
        missing = [name for name in required if name not in arguments]
        if missing:
            return f"Missing required argument(s): {', '.join(missing)}."
        # The limits go back last, when the refusal has let go of the big objects: with no
        # memory left, even that call can fail.
        with _limited_resources():
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    answer = main(**arguments)
            except OfficeToolError as error:
                answer = str(error)
            except MemoryError:
                answer = (
                    "The file needs too much memory for this tool, so nothing was changed. "
                    "Split it into smaller files."
                )
            except _TookTooLong:
                answer = (
                    "The file takes too long to process, so the tool stopped. "
                    "Split it into smaller files."
                )
        if len(answer) > _MAX_ANSWER_CHARACTERS:
            notice = f"\n\n[The answer was longer than {_MAX_ANSWER_CHARACTERS:,} characters and was cut.]"
            answer = answer[: _MAX_ANSWER_CHARACTERS - len(notice)] + notice
        return answer

    return run


@contextmanager
def _limited_resources() -> Iterator[None]:
    """Make a file that needs too much memory or time fail here, not block the shared worker."""
    try:
        import resource
    except ImportError:  # Windows
        yield
        return

    def stop(signal_number, _frame) -> None:
        # The system sends the signal again every second, also while the refusal is on its way.
        signal.signal(signal_number, signal.SIG_IGN)
        raise _TookTooLong

    cpu_seconds = math.ceil(time.process_time()) + _MAX_CPU_SECONDS
    previous_handler = signal.signal(signal.SIGXCPU, stop)
    try:
        with (
            _soft_limit(resource.RLIMIT_DATA, _MAX_MEMORY_BYTES),
            _soft_limit(resource.RLIMIT_CPU, cpu_seconds),
        ):
            yield
    finally:
        signal.signal(signal.SIGXCPU, previous_handler)


@contextmanager
def _soft_limit(kind: int, value: int) -> Iterator[None]:
    """Lower a limit of this process, unless a lower one holds already."""
    import resource

    soft, hard = resource.getrlimit(kind)
    if soft == resource.RLIM_INFINITY or soft > value:
        resource.setrlimit(kind, (value, hard))
    try:
        yield
    finally:
        resource.setrlimit(kind, (soft, hard))


# ---- files ----


def check_extension(path: str, extension: str, *, also: tuple[str, ...] = ()) -> None:
    """Refuse a path that ends in neither `extension` nor one of `also`."""
    actual = posixpath.splitext(path)[1].lower()
    if actual == extension or actual in also:
        return
    article = "a" if extension == ".docx" else "an"
    message = f"'{path}' is not {article} {extension} file."
    if actual in _CONVERTIBLE_EXTENSIONS[extension]:
        message += f" Save it as {extension} first"
        if actual in _TOOLS_BY_EXTENSION:
            message += f", or use the {_TOOLS_BY_EXTENSION[actual]} tools"
        message += "."
    elif actual in _TOOLS_BY_EXTENSION:
        message += f" Use the {_TOOLS_BY_EXTENSION[actual]} tools for {actual} files."
    raise OfficeToolError(message)


@contextmanager
def opening(path: str) -> Iterator[None]:
    """Turn whatever a library raises on a bad file into one refusal.

    Wrap only the library's reading in it, never the tool's own logic.
    """
    try:
        yield
    except (OfficeToolError, MemoryError):
        raise
    # A damaged file makes the libraries raise almost anything: KeyError, TypeError,
    # BadZipFile, XMLSyntaxError, zlib.error...
    except Exception as error:
        # How lxml reports that its C library got no memory.
        if type(error).__name__ == "XMLSyntaxError" and error.code in (1, 2):
            raise MemoryError from error
        raise OfficeToolError(
            f"'{path}' can't be opened: it is damaged, password-protected, or another "
            "kind of file with the wrong extension."
        ) from error


@contextmanager
def _storage_refusals() -> Iterator[None]:
    try:
        yield
    except (PermissionError, ValueError, RuntimeError) as error:
        raise OfficeToolError(str(error)) from error


def _may_be_xml(name: str, start: bytes) -> bool:
    return name.lower().endswith((".xml", ".rels")) or _XML_START.match(start) is not None


def _check_package(content: bytes, path: str, *, limits_xml: bool) -> None:
    """Refuse a file that is damaged, or that unpacks to more than the worker can parse.

    Unpacks every part in small chunks and counts what comes out. The size a zip header
    claims can't be trusted: zipfile unpacks all the data first and then cuts it to that size.
    """
    unpacked_bytes = xml_bytes = xml_elements = copy_steps = 0
    with opening(path), zipfile.ZipFile(io.BytesIO(content)) as package:
        for entry in package.infolist():
            # Office uses only these two, and the others can't be unpacked in small chunks.
            if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise zipfile.BadZipFile("unexpected compression")
            claimed_bytes = entry.file_size
            entry.file_size = _MAX_UNPACKED_BYTES + 1
            entry_bytes = entry_elements = entry_namespaces = 0
            is_xml = False
            previous_end = b""
            with package.open(entry) as part:
                while chunk := part.read(_CHUNK_BYTES):
                    if not entry_bytes:
                        is_xml = _may_be_xml(entry.filename, chunk)
                        if _OTHER_ENCODING.match(chunk.replace(b"\0", b"")):
                            raise ValueError("unexpected XML encoding")
                    entry_bytes += len(chunk)
                    unpacked_bytes += len(chunk)
                    if unpacked_bytes > _MAX_UNPACKED_BYTES:
                        raise OfficeToolError(
                            f"'{path}' unpacks to more than 50 MB, the limit for Office files."
                        )
                    if is_xml:
                        # Without the zero bytes, UTF-16 text reads like ASCII.
                        text = chunk.replace(b"\0", b"")
                        joined = previous_end + text
                        if _XML_GROWTH.search(joined):
                            raise ValueError("unexpected XML declaration")
                        entry_namespaces += len(_NAMESPACE.findall(joined))
                        entry_namespaces -= len(_NAMESPACE.findall(previous_end))
                        previous_end = text[-10:]
                        # An end tag cut in two by the chunks counts as one element too many.
                        entry_elements += text.count(b"<") - text.count(b"</")
            if entry_bytes != claimed_bytes:
                raise zipfile.BadZipFile("wrong size in the header")
            if is_xml:
                xml_bytes += entry_bytes
                xml_elements += entry_elements
                copy_steps = max(copy_steps, entry_elements * entry_namespaces)
    if limits_xml and xml_bytes > _MAX_XML_BYTES:
        raise OfficeToolError(
            f"'{path}' holds {xml_bytes} bytes of XML when unpacked, over the 20 MB limit. "
            "It has too much text or too many cells for this tool."
        )
    if limits_xml and xml_elements > _MAX_XML_ELEMENTS:
        raise OfficeToolError(
            f"'{path}' has more than 1,000,000 XML elements (every cell, paragraph and format is "
            "one or more), too many for this tool. Split it into smaller files."
        )
    if limits_xml and copy_steps > _MAX_COPY_STEPS:
        raise OfficeToolError(
            f"'{path}' declares too many XML namespaces for its size, so this tool can't process "
            "it safely."
        )


class OfficeStorage:
    """EpicStaff storage for Office files: checks sizes and raises only `OfficeToolError`."""

    def __init__(self) -> None:
        from epicstaff_storage import EpicStaffStorage

        self._storage = EpicStaffStorage()

    def exists(self, path: str) -> bool:
        with _storage_refusals():
            return self._storage.exists(path)

    def read(self, path: str, *, limits_xml: bool = True) -> bytes:
        """Return the file, refusing one too big to parse in the worker all tools share.

        Args:
            limits_xml: False for a tool that streams the big parts instead of loading them.
        """
        try:
            with _storage_refusals():
                stored_bytes = self._storage.info(path)["size"]
                if stored_bytes > _MAX_STORED_BYTES:
                    raise OfficeToolError(
                        f"'{path}' is {stored_bytes} bytes, over the 10 MB limit for Office files."
                    )
                content = self._storage.read_bytes(path)
        except FileNotFoundError as error:
            raise OfficeToolError(f"File not found: {path}") from error

        _check_package(content, path, limits_xml=limits_xml)
        return content

    def write(self, path: str, content: bytes) -> None:
        with _storage_refusals():
            self._storage.write_bytes(path, content)

    def check_template_paths(
        self, template_path: str, output_path: str, extension: str, *, overwrite: bool
    ) -> None:
        """Refuse an output that would replace the template or, without `overwrite`, any file."""
        from epicstaff_storage.path_safety import sanitize_storage_path

        check_extension(template_path, extension)
        if posixpath.splitext(output_path)[1].lower() != extension:
            raise OfficeToolError(
                f"output_path must end with {extension}, like the template: this tool can't "
                "convert a file."
            )
        with _storage_refusals():
            template, output = (
                sanitize_storage_path(path, allow_empty=True, allow_leading_slash=True)
                for path in (template_path, output_path)
            )
        if template == output:
            raise OfficeToolError("output_path must differ from template_path.")
        if not overwrite and self.exists(output_path):
            raise OfficeToolError(
                f"'{output_path}' already exists. Set overwrite=true to replace it, "
                "or choose another output_path."
            )


# ---- text ----


def clean_text(text: str) -> str:
    """Use `\\n` for every line break and drop the control characters XML can't hold."""
    return _UNSTORABLE_CHARACTERS.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def is_cell_value(value: object) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    return value is None or isinstance(value, str | int)


def as_text(value: object) -> str:
    return "" if value is None else clean_text(str(value))


def edit_pieces(pieces: list[str], edits: list[Edit]) -> list[str]:
    """Apply edits to a text that is stored in pieces, keeping the piece boundaries.

    Args:
        pieces: The text, split the way the file stores it.
        edits: (start, end, replacement), sorted and not overlapping. Positions count over
            all the pieces together. A replacement goes into the piece that holds its start.
    """
    edited = []
    index = 0
    piece_start = 0
    for piece in pieces:
        piece_end = piece_start + len(piece)
        cursor = piece_start
        parts = []
        while index < len(edits) and edits[index][0] < piece_end:
            start, end, replacement = edits[index]
            if start >= piece_start:
                parts += [piece[cursor - piece_start : start - piece_start], replacement]
            cursor = min(end, piece_end)
            if end > piece_end:
                break
            index += 1
        parts.append(piece[cursor - piece_start :])
        edited.append("".join(parts))
        piece_start = piece_end
    return edited


def find_matches(
    paragraph_texts: Iterable[tuple], text: str, *, argument: str, path: str, read_tool: str
) -> list[tuple]:
    """Return every match of `text` as (paragraph, start, end); none is a refusal.

    Args:
        paragraph_texts: The searched paragraphs as (paragraph, its text).
        argument: The tool argument the text came from, named in the refusal.
        read_tool: The tool that shows the text of such a file.
    """
    matches = []
    for paragraph, content in paragraph_texts:
        start = content.find(text)
        while start != -1:
            matches.append((paragraph, start, start + len(text)))
            start = content.find(text, start + len(text))
    if not matches:
        raise OfficeToolError(
            f"{argument} not found in '{path}'. It must match the text exactly and stay inside "
            f"one paragraph or table cell line. Check the text with {read_tool}; its marks "
            "(#, -, 1., |, [text](url)) are not part of the document. The document may also use "
            "non-breaking spaces or curly quotes where you typed plain ones."
        )
    return matches


_MAX_REPLACEMENTS = 10_000


def matches_to_replace(
    found: list[tuple],
    field_mask: Callable[..., list[bool]],
    *,
    replace_all: bool,
    path: str,
    program: str,
) -> list[tuple]:
    """Return the matches of `old_text` outside fields, refusing a number the agent didn't ask for.

    Args:
        field_mask: Tells for each character of a paragraph if a field fills it in.
        program: The program that fills in the fields, named in the refusal.
    """
    matches = []
    for paragraph, group in groupby(found, key=lambda match: match[0]):
        is_in_field = field_mask(paragraph)
        matches += [match for match in group if not any(is_in_field[match[1] : match[2]])]
    if not matches:
        raise OfficeToolError(
            f"old_text is part of a field in '{path}', such as a page number, a date or a "
            f"table of contents. {program} fills in that text itself, so nothing was changed."
        )
    if len(matches) > 1 and not replace_all:
        raise OfficeToolError(
            f"old_text found {len(matches)} times in '{path}', it must be unique. Add more "
            "surrounding text, or pass replace_all=true to replace every occurrence."
        )
    if len(matches) > _MAX_REPLACEMENTS:
        raise OfficeToolError(
            f"old_text found {len(matches)} times in '{path}'. One call can replace at most "
            "10,000. Nothing was changed. Use a longer old_text."
        )
    return matches


def numbered_blocks(
    blocks: list[str], read_the_rest: Callable[[], str], *, path: str, offset: int, limit: int
) -> str:
    """Return a read tool's answer: one page of a document's blocks, each with its number.

    Args:
        read_the_rest: Returns what follows the body, such as headers and comments. Only the
            page with the last block shows it.
    """
    if blocks and offset > len(blocks):
        raise OfficeToolError(
            f"offset {offset} is out of range: '{path}' has {len(blocks)} blocks."
        )

    shown, last, notices = _page(blocks, offset, limit) if blocks else ([], 0, [])
    if not blocks:
        shown.append(f"'{path}' has no text in its body.")
    if last < len(blocks):
        notices.append(
            f"Showing blocks {offset}-{last} of {len(blocks)}. Pass offset={last + 1} to read on."
        )
    else:
        rest = read_the_rest()
        free_characters = max(MAX_CONTENT_CHARACTERS - sum(len(text) + 1 for text in shown), 0)
        if len(rest) > free_characters:
            rest = rest[:free_characters]
            notices.append(
                "The text after the body (headers, comments...) did not fit and was cut."
            )
            if offset < last:
                notices.append(f"Pass offset={last} to see more of it.")
        if rest:
            shown.append(rest)
    if notices:
        shown.append("\n" + " ".join(notices))
    return "\n".join(shown)


def _page(blocks: list[str], offset: int, limit: int) -> tuple[list[str], int, list[str]]:
    """Return the shown blocks, the number of the last one, and notices about what is cut."""
    shown = []
    notices = []
    free_characters = MAX_CONTENT_CHARACTERS
    number = offset - 1
    for block in blocks[offset - 1 : offset - 1 + limit]:
        text = f"[{number + 1}] {block}"
        if len(text) + 1 > free_characters:
            if shown:
                break
            text = text[: free_characters - 1]
            notices.append(f"Block {offset} is too long to show whole and was cut.")
        shown.append(text)
        free_characters -= len(text) + 1
        number += 1
    return shown, number, notices


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ---- placeholders ----

_PLACEHOLDER = re.compile(r"\{\{\s*([\w-]+(?:\.[\w-]+)?)\s*\}\}")


def placeholder_names(text: str) -> list[str]:
    return _PLACEHOLDER.findall(text)


class Placeholders:
    """The values for one template, and which of its placeholders they filled.

    Args:
        values: One {"name": ..., "value": ...} for each placeholder.
        tables: The lists that repeat a table row, each {"name", "columns", "rows"}.
    """

    def __init__(self, values: list[dict], tables: list[dict] | None = None) -> None:
        if not isinstance(values, list) or not all(
            isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
            and "value" in entry
            and is_cell_value(entry["value"])
            for entry in values
        ):
            raise OfficeToolError(
                'values must be a list like [{"name": "client", "value": "ACME"}], '
                "with one text, finite number or boolean per name."
            )
        self.values: dict[str, object] = {}
        for entry in values:
            if entry["name"] in self.values:
                raise OfficeToolError(f"values has the name '{entry['name']}' more than once.")
            self.values[entry["name"]] = entry["value"]
        self.rows_by_table = _rows_by_table(tables or [])
        self._column_names = [
            f"{table['name']}.{column}" for table in tables or [] for column in table["columns"]
        ]
        self._seen: set[str] = set()
        self._not_filled: dict[str, None] = {}

    def match(self, text: str, row_values: dict | None = None) -> list[tuple[int, int, object]]:
        """Return (start, end, value) for each placeholder in `text` that has a value.

        Args:
            row_values: More values, valid for this text only (one row of a repeated table).
        """
        values = {**self.values, **row_values} if row_values else self.values
        matches = []
        for found in _PLACEHOLDER.finditer(text):
            name = found[1]
            self._seen.add(name)
            if name in values:
                matches.append((found.start(), found.end(), values[name]))
            else:
                self._not_filled[name] = None
        return matches

    def leave_unfilled(self, text: str) -> None:
        """Record placeholders that stay as they are whatever the values say."""
        for name in placeholder_names(text):
            self._seen.add(name)
            self._not_filled[name] = None

    def mark_removed(self, text: str) -> None:
        """Record placeholders that leave the document unfilled, with the row they were in."""
        self._seen.update(placeholder_names(text))

    def check_names(self, template_path: str) -> None:
        """Refuse a template without placeholders, and names that look like wrong guesses.

        A name the template doesn't have is only reported when no placeholder lacks a value.
        """
        if not self._seen:
            raise OfficeToolError(
                f"'{template_path}' has no placeholders like {{{{name}}}}, so nothing was written."
            )
        unknown = self._unknown_names()
        # A placeholder in a formula or a field stays unfilled, also with a value.
        given = {*self.values, *self._column_names}
        without_value = [name for name in self._not_filled if name not in given]
        if unknown and without_value:
            raise OfficeToolError(
                "Nothing was written: the template has no placeholder that this tool can fill with "
                f"the name {', '.join(unknown)}. Call again with only names from the template. "
                f"Still without a value: {', '.join(without_value)}."
            )

    def _unknown_names(self) -> list[str]:
        return [name for name in (*self.values, *self._column_names) if name not in self._seen]

    def report(self) -> str:
        """Name the placeholders left in the document and the given names it doesn't use."""
        unknown = self._unknown_names()
        lines = []
        if self._not_filled:
            lines.append(f"\nNot filled: {', '.join(self._not_filled)}")
        if unknown:
            lines.append(f"\nNot in the template: {', '.join(unknown)}")
        return "".join(lines)


def _rows_by_table(tables: list[dict]) -> dict[str, list[dict[str, object]]]:
    """Return each table's rows as {"items.title": value}, by table name."""
    rows_by_table = {}
    for table in tables:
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


def remove_element(element) -> None:
    """Remove an element, emptied from the inside out first.

    What lxml does for a full one takes (elements in it)² steps, in one call that the time
    limit can't stop.
    """
    from lxml import etree

    for _, part in etree.iterwalk(element):
        part.clear()
    element.getparent().remove(element)


class TemplateFiller:
    """Fills a document in one pass, so a value is never read as a placeholder itself.

    A subclass knows how a format stores paragraphs, fields and table rows.
    """

    paragraph_tags: tuple[str, ...]
    row_tag: str
    # Elements whose text is left alone.
    skipped_tags: tuple[str, ...] = ()

    def __init__(self, placeholders: Placeholders) -> None:
        self._placeholders = placeholders

    def paragraph_text(self, paragraph) -> str:
        raise NotImplementedError

    def field_mask(self, paragraph) -> list[bool]:
        """Tell for each character of the paragraph's text if a field fills it in."""
        raise NotImplementedError

    def edit_paragraph(self, paragraph, edits: list[Edit]) -> None:
        raise NotImplementedError

    def remove_row(self, row) -> None:
        """Remove a table row, and what can't stay without rows."""
        raise NotImplementedError

    def fill(self, element, row_values: dict | None = None) -> None:
        """Fill everything in `element`, repeating the table rows that ask for it."""
        self._fill_children(element, row_values)

    def _fill_children(self, element, row_values: dict | None) -> None:
        following = element[0] if len(element) else None
        # Not a list of the children: in a big document that takes more memory than the XML.
        while (child := following) is not None:
            following = child.getnext()
            if child.tag in self.skipped_tags:
                continue
            if child.tag == self.row_tag and (table_name := self._repeated_table(child)):
                self._repeat_row(
                    child, self._placeholders.rows_by_table[table_name], row_values or {}
                )
                continue
            if child.tag in self.paragraph_tags:
                self._fill_paragraph(child, row_values)
            # A paragraph can hold text boxes, with paragraphs of their own.
            self._fill_children(child, row_values)

    def _fill_paragraph(self, paragraph, row_values: dict | None) -> None:
        text = self.paragraph_text(paragraph)
        matches = self._placeholders.match(text, row_values)
        if not matches:
            return
        is_in_field = self.field_mask(paragraph)
        edits = []
        for start, end, value in matches:
            if any(is_in_field[start:end]):
                # The program would put the old text back when it updates the field.
                self._placeholders.leave_unfilled(text[start:end])
            else:
                edits.append((start, end, as_text(value)))
        if edits:
            self.edit_paragraph(paragraph, edits)

    def _repeated_table(self, row) -> str | None:
        for paragraph in row.iter(*self.paragraph_tags):
            # A row of a table inside this row repeats on its own.
            if next(paragraph.iterancestors(self.row_tag)) is not row:
                continue
            for name in placeholder_names(self.paragraph_text(paragraph)):
                table_name = name.partition(".")[0]
                if "." in name and table_name in self._placeholders.rows_by_table:
                    return table_name
        return None

    def _repeat_row(self, row, items: list[dict], row_values: dict) -> None:
        for item in items:
            copy = deepcopy(row)
            row.addprevious(copy)
            self.fill(copy, {**row_values, **item})
        if not items:
            for paragraph in row.iter(*self.paragraph_tags):
                self._placeholders.mark_removed(self.paragraph_text(paragraph))
        self.remove_row(row)


# ---- Word ----


def word_tag(name: str) -> str:
    return f"{{http://schemas.openxmlformats.org/wordprocessingml/2006/main}}{name}"


_FIELD_MARK = word_tag("fldChar")
_SIMPLE_FIELD = word_tag("fldSimple")
_RUN = word_tag("r")
_TEXT = word_tag("t")
_BREAK = word_tag("br")
_FIXED_TEXTS = {
    word_tag("tab"): "\t",
    word_tag("ptab"): "\t",
    word_tag("cr"): "\n",
    word_tag("noBreakHyphen"): "-",
}
# Tracked deletions (w:del) and the old place of moved text (w:moveFrom) are left out on
# purpose: the reader of the document doesn't see them.
_RUN_WRAPPERS = frozenset(
    map(
        word_tag,
        [
            "hyperlink",
            "ins",
            "moveTo",
            "sdt",
            "sdtContent",
            "smartTag",
            "customXml",
            "fldSimple",
            "dir",
            "bdo",
        ],
    )
)


def open_document(storage: OfficeStorage, path: str):
    import docx

    content = storage.read(path)
    with opening(path):
        document = docx.Document(io.BytesIO(content))
        if document.element.body is None:
            raise ValueError("the document has no body")
    return document


def save_document(storage: OfficeStorage, path: str, document) -> None:
    output = io.BytesIO()
    document.save(output)
    storage.write(path, output.getvalue())


def headers_and_footers(document) -> list:
    """Return the root element of each header and footer the document uses, once each."""
    from docx.oxml.ns import qn

    relationships = document.part.rels
    roots = {}
    for reference in document.element.body.iter(
        word_tag("headerReference"), word_tag("footerReference")
    ):
        relationship_id = reference.get(qn("r:id"))
        if relationship_id in relationships:
            part = relationships[relationship_id].target_part
            roots[part.partname] = part.element
    return list(roots.values())


def paragraphs(root) -> Iterator:
    """Yield the paragraphs under `root`, in tables too, but not the ones in text boxes.

    Word stores a text box twice, for new and old versions, so its text would count double.
    """
    for paragraph in root.iter(word_tag("p")):
        if next(paragraph.iterancestors(word_tag("txbxContent")), None) is None:
            yield paragraph


def text_pieces(container) -> list[tuple]:
    """Return the visible text of a paragraph as (element, text), in reading order."""
    pieces = []
    for child in container:
        if child.tag in _RUN_WRAPPERS:
            pieces += text_pieces(child)
        elif child.tag == _RUN:
            for element in child:
                if element.tag == _TEXT:
                    # Word shows a line break inside w:t as a space; its real ones are w:br.
                    pieces.append((element, (element.text or "").replace("\n", " ")))
                elif element.tag in _FIXED_TEXTS:
                    pieces.append((element, _FIXED_TEXTS[element.tag]))
                elif element.tag == _BREAK and element.type == "textWrapping":
                    pieces.append((element, "\n"))
    return pieces


def paragraph_text(paragraph) -> str:
    return "".join(text for _, text in text_pieces(paragraph))


def field_results(root) -> set:
    """Return the text elements that a field fills, such as a page number or a table of contents.

    Word replaces them when it updates the field, which can span many paragraphs.
    """
    text_tags = (_TEXT, _BREAK, *_FIXED_TEXTS)
    results = set()
    # For each field that is open here: has its code ended and its result started?
    open_fields: list[bool] = []
    for element in root.iter(_FIELD_MARK, *text_tags):
        mark = element.get(word_tag("fldCharType")) if element.tag == _FIELD_MARK else None
        if mark == "begin":
            open_fields.append(False)
        elif mark == "separate" and open_fields:
            open_fields[-1] = True
        elif mark == "end" and open_fields:
            open_fields.pop()
        elif mark is None and any(open_fields):
            results.add(element)
    for field in root.iter(_SIMPLE_FIELD):
        results.update(field.iter(*text_tags))
    return results


def field_mask(paragraph, results: set) -> list[bool]:
    """Tell for each character of the paragraph's text if it is in one of the `field_results`."""
    return [element in results for element, text in text_pieces(paragraph) for _ in text]


def edit_paragraph(paragraph, edits: list[Edit]) -> None:
    """Replace parts of a paragraph; each replacement takes the format of its first character."""
    pieces = text_pieces(paragraph)
    edited = edit_pieces([text for _, text in pieces], edits)
    for (element, old_text), new_text in zip(pieces, edited, strict=True):
        if new_text != old_text:
            _unbind(element)
            _replace_with_text(element, new_text)


def _unbind(element) -> None:
    """Cut the text loose from a document property, whose value Word would show instead."""
    for control in element.iterancestors(word_tag("sdt")):
        for properties in control.iterchildren(word_tag("sdtPr")):
            for binding in list(properties.iterchildren("{*}dataBinding")):
                remove_element(binding)


def _replace_with_text(element, text: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    for part in re.split(r"([\n\t])", text):
        if part == "\n":
            element.addprevious(OxmlElement("w:br"))
        elif part == "\t":
            element.addprevious(OxmlElement("w:tab"))
        elif part:
            text_element = OxmlElement("w:t")
            text_element.text = part
            text_element.set(qn("xml:space"), "preserve")
            element.addprevious(text_element)
    remove_element(element)


def find_text(searched_paragraphs: Iterable, text: str, *, argument: str, path: str) -> list[tuple]:
    """Return every match of `text` as (paragraph, start, end); none is a refusal."""
    texts = ((paragraph, paragraph_text(paragraph)) for paragraph in searched_paragraphs)
    return find_matches(texts, text, argument=argument, path=path, read_tool="Word Read Tool")


# ---- Excel ----

MAX_ROW = 1_048_576
MAX_COLUMN = 16_384

_MAX_CELL_CHARACTERS = 32_767
_MAX_FORMULA_CHARACTERS = 8_192
_MAX_EXPANDED_CELLS = 1_000_000
_MAX_LOST_NAMES = 20
_MAX_LOST_NAME_CHARACTERS = 100

_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
# Excel keeps 15 digits of a number and turns the rest into zeros.
_MAX_NUMBER_DIGITS = 15
# Longer whole numbers show as 4.00638E+12 in the General format.
_MAX_GENERAL_DIGITS = 11
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DATE_AND_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?")


def select_sheet(workbook, name: str | None):
    """Return the worksheet with this name, or the first one; None when the name is unknown.

    Names are compared the way Excel does, ignoring case.
    """
    if not name:
        if not workbook.worksheets:
            raise OfficeToolError("The workbook has no worksheet, only charts.")
        return workbook.worksheets[0]
    for title in workbook.sheetnames:
        if title.lower() == name.lower():
            sheet = workbook[title]
            if sheet not in workbook.worksheets:
                raise OfficeToolError(f"Sheet '{title}' holds only a chart, it has no cells.")
            return sheet
    return None


def filled_cells(sheet) -> list:
    """Return the cells that hold a value.

    `iter_rows` would create every cell up to the last one, and a single stray cell in the
    bottom right corner makes that 17 billion.
    """
    return [cell for cell in sheet._cells.values() if cell.value is not None]


def value_text(value: object) -> str:
    """Return a cell value on one line, close to how Excel shows it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).upper()
    if isinstance(value, float):
        # 15 digits is what Excel shows: 0.3, not 0.30000000000000004.
        return f"{value:.15g}"
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        value = value.date()
    return re.sub(r"\r\n|[\t\r\n]", " ", str(value))


def formula_text(formula: object) -> str:
    # Array formulas are objects with the formula in `text`; data tables have none.
    return formula if isinstance(formula, str) else getattr(formula, "text", None) or "=TABLE()"


class CellInput(NamedTuple):
    """What a cell gets: the value in the type it looks like, or None for an empty cell."""

    value: str | int | float | date | None
    is_formula: bool = False
    is_forced_text: bool = False


def cell_input(value: object, *, allow_formula: bool) -> CellInput:
    """Turn a value from the agent into a number, date, formula, text or nothing.

    Args:
        allow_formula: False keeps text that starts with `=` as text.
    """
    if isinstance(value, str):
        value = clean_text(value)
        if value.startswith("'"):
            return CellInput(value[1:] or None, is_forced_text=True)
        if value.startswith("=") and len(value) > 1:
            return CellInput(value, is_formula=allow_formula, is_forced_text=not allow_formula)
        value = _number_or_date(value)
    elif isinstance(value, int) and abs(value) >= 10**_MAX_NUMBER_DIGITS:
        value = str(value)
    return CellInput(None if value == "" else value)


def set_cell(cell, value: object, *, allow_formula: bool) -> None:
    """Store a value in a cell of an Excel sheet, see `cell_input`."""
    value, is_formula, is_forced_text = cell_input(value, allow_formula=allow_formula)
    if isinstance(value, str):
        if len(value) > _MAX_CELL_CHARACTERS:
            raise OfficeToolError(
                f"The text for cell {cell.coordinate} has {len(value)} characters. "
                "An Excel cell holds at most 32,767. Nothing was written."
            )
        if is_formula and len(value) > _MAX_FORMULA_CHARACTERS:
            raise OfficeToolError(
                f"The formula for cell {cell.coordinate} has {len(value)} characters. "
                "Excel allows at most 8,192. Nothing was written."
            )

    cell.value = value
    if (
        isinstance(cell.value, int)
        and abs(cell.value) >= 10**_MAX_GENERAL_DIGITS
        and cell.number_format == "General"
    ):
        cell.number_format = "0"
    if isinstance(cell.value, str) and not is_formula:
        # openpyxl makes any text that starts with "=" a formula.
        cell.data_type = "s"
    # The mark Excel sets for a typed leading ': without it, editing the cell in Excel turns
    # "=1+1" back into a formula and "007" into a number.
    is_marked = is_forced_text and re.match(r"[=+\-@0-9]", value or "") is not None
    if cell.quotePrefix != is_marked:
        cell.quotePrefix = is_marked


def _number_or_date(text: str) -> str | int | float | date:
    if _NUMBER.fullmatch(text):
        digits = text.lstrip("-").replace(".", "").lstrip("0")
        if len(digits) > _MAX_NUMBER_DIGITS:
            return text
        return float(text) if "." in text else int(text)
    try:
        if _DATE.fullmatch(text):
            moment = date.fromisoformat(text)
        elif _DATE_AND_TIME.fullmatch(text):
            moment = datetime.fromisoformat(text)
        else:
            return text
    except ValueError:
        return text
    # Excel has no dates before 1900.
    return moment if moment.year >= 1900 else text


class EditableWorkbook:
    """An existing workbook opened for changes, which refuses to save if content would go."""

    def __init__(self, storage: OfficeStorage, path: str) -> None:
        import openpyxl

        self.path = path
        self._original = storage.read(path)
        with opening(path):
            _check_expanded_ranges(self._original, path)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                # Without rich_text, text with mixed formatting in one cell loses it.
                self.workbook = openpyxl.load_workbook(io.BytesIO(self._original), rich_text=True)
        self._library_warnings = [str(warning.message) for warning in caught]
        for sheet in self.workbook.worksheets:
            _empty_linked_cells(sheet)

    def to_bytes(self) -> bytes:
        _rename_table_columns(self.workbook)
        output = io.BytesIO()
        self.workbook.save(output)
        content = output.getvalue()
        lost = _lost_content(self._original, content, self._library_warnings)
        if _has_values_under_merged_cells(self._original, self.workbook):
            lost.append("values hidden under merged cells")
        if lost:
            names = [name[:_MAX_LOST_NAME_CHARACTERS] for name in lost[:_MAX_LOST_NAMES]]
            if len(lost) > _MAX_LOST_NAMES:
                names.append(f"and {len(lost) - _MAX_LOST_NAMES} more")
            raise OfficeToolError(
                f"Nothing was written: '{self.path}' has content that would be lost, because "
                f"this tool can't keep it when it saves the file: {', '.join(names)}."
            )
        return content


def formula_notice(workbook) -> str:
    """Tell the agent about formulas, which have no value until Excel opens the file."""
    if not any(
        cell.data_type == "f" for sheet in workbook.worksheets for cell in filled_cells(sheet)
    ):
        return ""
    return (
        "\nThe workbook has formulas. They are calculated when the file is opened in Excel; "
        "until then they have no value."
    )


def _check_expanded_ranges(content: bytes, path: str) -> None:
    """Refuse merged cells, links and notes that openpyxl would expand into millions of cells."""
    from xml.etree.ElementTree import ParseError, iterparse

    from openpyxl.utils import range_boundaries

    cells = 0
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        for name in package.namelist():
            with package.open(name) as part:
                if not _may_be_xml(name, part.peek(16)):
                    continue
                try:
                    for _, element in iterparse(part):
                        kind = element.tag.rpartition("}")[2]
                        if (
                            kind in ("mergeCell", "hyperlink", "comment")
                            and "ref" in element.attrib
                        ):
                            left, top, right, bottom = range_boundaries(element.get("ref"))
                            width = (right or MAX_COLUMN) - (left or 1) + 1
                            cells += width * ((bottom or MAX_ROW) - (top or 1) + 1)
                        element.clear()
                except ParseError:
                    # Not a sheet, or openpyxl fails on it too.
                    continue
    if cells > _MAX_EXPANDED_CELLS:
        raise OfficeToolError(
            f"'{path}' can't be opened: its merged cells, links and notes cover {cells} cells, "
            "over the limit of 1,000,000."
        )


def _empty_linked_cells(sheet) -> None:
    """Empty the cells openpyxl filled: it gives every empty cell with a link the link's target."""
    from openpyxl.styles import Alignment

    for cell in sheet._cells.values():
        link = cell.hyperlink
        # `is`: a text from the file that equals the target is another object, and has to stay.
        if link is None or cell.value is None or cell.value is not (link.target or link.location):
            continue
        cell.value = None
        if not cell.has_style:
            # openpyxl leaves out an empty cell without a style, and its link with it.
            # General is what Excel uses anyway.
            cell.alignment = Alignment(horizontal="general")


def _has_values_under_merged_cells(content: bytes, workbook) -> bool:
    """Tell if merged cells hide values: openpyxl drops them, so this reads the file again."""
    import openpyxl
    from openpyxl.cell import MergedCell

    merged_sheets = [sheet for sheet in workbook.worksheets if sheet.merged_cells.ranges]
    if not merged_sheets:
        return False
    original = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
    for sheet in merged_sheets:
        original_sheet = original[sheet.title]
        original_sheet.reset_dimensions()
        for row in original_sheet.iter_rows():
            for cell in row:
                if cell.value is not None and isinstance(
                    sheet._cells.get((cell.row, cell.column)), MergedCell
                ):
                    return True
    return False


_MAX_TABLE_HEADER_CHARACTERS = 255


def _rename_table_columns(workbook) -> None:
    """Rename table columns after their header cells; Excel calls a file damaged if they differ."""
    from openpyxl.utils import range_boundaries

    renamed = []
    for sheet in workbook.worksheets:
        for table in sheet.tables.values():
            if table.headerRowCount == 0:
                continue
            first_column, header_row, _, _ = range_boundaries(table.ref)
            names = set()
            for column_number, column in enumerate(table.tableColumns, start=first_column):
                cell = sheet.cell(header_row, column_number)
                name = as_text(cell.value)
                if not 1 <= len(name) <= _MAX_TABLE_HEADER_CHARACTERS or name.lower() in names:
                    raise OfficeToolError(
                        f"Nothing was written: cell {cell.coordinate} of sheet '{sheet.title}' is a "
                        "table header. Each column of a table needs its own name of 1 to 255 "
                        "characters."
                    )
                names.add(name.lower())
                if cell.data_type != "s":
                    cell.value = name
                    cell.data_type = "s"
                if _comparable(name) != _comparable(column.name):
                    renamed.append((table.displayName, column.name))
                column.name = name.replace("\n", "_x000a_")

    if not renamed:
        return
    formulas = [_comparable(formula) for formula in _formulas(workbook)]
    for table_name, column_name in renamed:
        uses_table = re.compile(rf"(?<![\w.]){re.escape(table_name.lower())}\[")
        reference = f"[{_comparable(column_name)}]"
        if any(reference in formula and uses_table.search(formula) for formula in formulas):
            raise OfficeToolError(
                f"Nothing was written: the header '{column_name}' of table '{table_name}' can't "
                "change, because it is used in a formula."
            )


def _comparable(name_or_formula: str) -> str:
    # A formula puts ' before the special characters of a column name.
    return name_or_formula.lower().replace("_x000a_", "\n").replace("'", "")


def _formulas(workbook) -> Iterator[str]:
    """Yield every formula that can use the name of a table column."""
    for sheet in workbook.worksheets:
        for cell in filled_cells(sheet):
            if cell.data_type == "f":
                yield formula_text(cell.value)
        for table in sheet.tables.values():
            for column in table.tableColumns:
                for formula in (column.calculatedColumnFormula, column.totalsRowFormula):
                    if formula is not None:
                        yield formula.text or ""
    for scope in (workbook, *workbook.worksheets):
        for name in scope.defined_names.values():
            yield name.attr_text or ""


# What openpyxl says about content it drops. None marks a warning about nothing lost.
_WARNING_LABELS = (
    ("Workbook contains no", None),
    ("Ignored Error extension", None),
    ("Sparkline Group extension", "sparklines"),
    ("Slicer List extension", "slicers"),
    ("Timeline Ref extension", "timelines"),
    ("Conditional Formatting extension", "newer conditional formatting (such as data bars)"),
    ("Data Validation extension", "data validation that uses another sheet"),
    ("Protected Range extension", "protected ranges"),
    ("Web Extension extension", "add-ins"),
    ("conditional formatting rule", "conditional formatting"),
    ("Shapes and drawings", "shapes"),
    ("Unable to read chart", "charts"),
    ("image", "pictures"),
    ("header or footer", "page headers or footers"),
    ("has a comment which will be removed", "comments on merged cells"),
    ("is marked as a date", "dates outside Excel's range"),
)

# Parts openpyxl never writes back whose path doesn't say what they are. Any other part that is
# not in _KEPT_PARTS is named by its path.
_DROPPED_PARTS = {
    r"xl/threadedComments/": "threaded comments",
    r"xl/ctrlProps/": "form controls",
    r"xl/diagrams/": "SmartArt",
    r"xl/charts/chartEx": "charts of newer types (such as waterfall)",
    r"xl/richData/": "linked data types or pictures in cells",
    r"xl/metadata\.xml": "dynamic array formulas",
    r"xl/featurePropertyBag/": "checkboxes in cells",
    r"docMetadata/": "the sensitivity label",
}

# Parts openpyxl writes back, or whose loss the user can't notice: Excel rebuilds the
# calculation chain, and printer settings belong to one printer.
_KEPT_PARTS = re.compile(
    r"\[Content_Types\]\.xml|.*\.rels|.*/|docProps/.*|customXml/.*"
    r"|xl/(workbook|styles|sharedStrings|calcChain)\.xml"
    r"|xl/(worksheets|chartsheets|theme|drawings|media|charts|tables|pivotTables|pivotCache"
    r"|externalLinks|comments|persons|printerSettings)/.*"
    r"|xl/comments[0-9]*\.xml"
)

# Parts openpyxl writes back one for one, so fewer of them means a loss.
_COUNTED_PARTS = {
    r"xl/worksheets/[^/]+\.xml": "sheets",
    r"xl/tables/[^/]+\.xml": "tables",
    r"xl/pivotTables/[^/]+\.xml": "pivot tables",
    r"xl/(comments/)?comments?[0-9]*\.xml": "comments",
}

_DROPPED_SHEET_ELEMENTS = {
    b"protectedRanges": "protected ranges",
    b"customSheetViews": "custom views",
    b"picture": "a sheet background",
    b"legacyDrawingHF": "pictures in page headers or footers",
    b"oleObjects": "embedded objects",
    b"controls": "form controls",
}
_DROPPED_SHEET_ELEMENT = re.compile(rb"<(?:\w+:)?(" + b"|".join(_DROPPED_SHEET_ELEMENTS) + rb")\b")

_DRAWING_LABELS = {
    "sp": "shapes",
    "cxnSp": "shapes",
    "grpSp": "grouped shapes",
    "pic": "pictures",
    "graphicFrame": "charts or SmartArt",
    "contentPart": "ink drawings",
    # Holds what older versions can't show: slicers, newer charts, form controls.
    "AlternateContent": "drawings of newer Excel versions",
}


def _lost_content(original: bytes, saved: bytes, library_warnings: list[str]) -> list[str]:
    """Name what the original workbook holds and the saved one doesn't, without repeats."""
    lost: dict[str, None] = {}
    with (
        zipfile.ZipFile(io.BytesIO(original)) as before,
        zipfile.ZipFile(io.BytesIO(saved)) as after,
    ):
        for name in before.namelist():
            label = _dropped_part_label(before, name)
            if label:
                lost[label] = None
            if re.fullmatch(r"xl/worksheets/[^/]+\.xml", name):
                for element in _DROPPED_SHEET_ELEMENT.findall(before.read(name)):
                    lost[_DROPPED_SHEET_ELEMENTS[element]] = None

        for pattern, label in _COUNTED_PARTS.items():
            count_before, count_after = (
                sum(1 for name in package.namelist() if re.fullmatch(pattern, name))
                for package in (before, after)
            )
            if count_after < count_before:
                lost[label] = None

        for kind in _drawing_objects(before) - _drawing_objects(after):
            lost[_DRAWING_LABELS[kind]] = None

    for message in library_warnings:
        label = _warning_label(message)
        if label:
            lost[label] = None
    return list(lost)


def _dropped_part_label(package: zipfile.ZipFile, name: str) -> str | None:
    for pattern, label in _DROPPED_PARTS.items():
        if re.match(pattern, name):
            return label
    # Power Query keeps its queries in a customXml part, often as UTF-16.
    if name.startswith("customXml/") and b"DataMashup" in package.read(name).replace(b"\0", b""):
        return "Power Query queries"
    if _KEPT_PARTS.fullmatch(name):
        return None
    # Without the number and the extension, ten parts of one kind are named once.
    return posixpath.splitext(name)[0].rstrip("0123456789") or name


def _warning_label(message: str) -> str | None:
    for fragment, label in _WARNING_LABELS:
        if fragment in message:
            return label
    # An unknown warning may be about a loss, so its own words are shown.
    return message


def _drawing_objects(package: zipfile.ZipFile) -> Counter:
    """Count the objects in every drawing of the workbook by the kind of their element."""
    from openpyxl.xml.functions import fromstring

    def count(element) -> None:
        for child in element:
            if not isinstance(child.tag, str):
                continue
            kind = child.tag.rpartition("}")[2]
            if kind in _DRAWING_LABELS:
                objects[kind] += 1
            if kind != "AlternateContent":
                count(child)

    objects: Counter = Counter()
    for name in package.namelist():
        if re.fullmatch(r"xl/drawings/[^/]+\.xml", name):
            count(fromstring(package.read(name)))
    return objects
