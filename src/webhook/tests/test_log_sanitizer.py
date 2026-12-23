import re

import pytest
from app.core.log_sanitizer import escape_control_characters
from loguru import logger

# Anything a terminal or log viewer acts on instead of printing: C0, DEL, C1 and the
# Unicode line and paragraph separators.
RAW_CONTROL_CHARACTER = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


def _sanitized(message: str) -> str:
    record = {"message": message}
    escape_control_characters(record)
    return record["message"]


@pytest.mark.parametrize(
    ("character", "visible"),
    [
        ("\r", "\\r"),
        ("\n", "\\n"),
        ("\t", "\\t"),
        ("\x1b", "\\x1b"),
        ("\x00", "\\x00"),
        ("\x7f", "\\x7f"),
        ("\x85", "\\x85"),
        ("\x9b", "\\x9b"),
        ("\u2028", "\\u2028"),
        ("\u2029", "\\u2029"),
    ],
    ids=["CR", "LF", "TAB", "ESC", "NUL", "DEL", "NEL", "CSI", "LINE-SEP", "PARAGRAPH-SEP"],
)
def test_control_character_is_logged_as_a_visible_escape(character, visible):
    sanitized = _sanitized(f"Webhook PATH: before{character}after")

    assert sanitized == f"Webhook PATH: before{visible}after"
    assert not RAW_CONTROL_CHARACTER.search(sanitized)


def test_printable_text_including_non_ascii_is_unchanged():
    message = "Webhook PATH: café/订单/🚀 | 100% {ok} \\n stays as typed"

    assert _sanitized(message) == message


def test_main_escapes_control_characters_in_format_arguments(logging_as_run_configures_it):
    """Request text reaches the log as a `{}` argument, so the escaping must apply after
    formatting, on every sink `main()` sets up or a later caller adds."""
    logger.warning("Webhook PATH: {} | {}", "forged\r\x1b[31mline", "tail\n")

    assert logging_as_run_configures_it == ["Webhook PATH: forged\\r\\x1b[31mline | tail\\n\n"]
