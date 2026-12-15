from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Record exists only in loguru's type stubs, not at runtime.
    from loguru import Record

# C0 controls, DEL and C1 controls, plus the Unicode line and paragraph separators that
# some log viewers render as line breaks.
_CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_NAMED_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}


def _escape(match: re.Match[str]) -> str:
    character = match.group()
    if character in _NAMED_ESCAPES:
        return _NAMED_ESCAPES[character]
    code_point = ord(character)
    return f"\\x{code_point:02x}" if code_point <= 0xFF else f"\\u{code_point:04x}"


def escape_control_characters(record: Record) -> None:
    """Replace control characters in a log message with visible escapes, in place.

    Log messages carry request-controlled text, such as the path of an unauthenticated
    webhook request, which uvicorn has already percent-decoded. A raw carriage return
    could forge a log line and an ANSI escape could rewrite what an operator's terminal
    shows. Meant as the loguru patcher, which runs after the message is formatted with
    its arguments and before any sink sees it.
    """
    record["message"] = _CONTROL_CHARACTER.sub(_escape, record["message"])
