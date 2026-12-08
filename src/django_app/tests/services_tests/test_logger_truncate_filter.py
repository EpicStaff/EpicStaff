import pytest

from utils.logger import MAX_LOG_LENGTH, truncate_filter


@pytest.mark.parametrize(
    ("message", "extra", "expected"),
    [
        ("x" * (MAX_LOG_LENGTH + 50), {}, "x" * MAX_LOG_LENGTH + "..."),
        ("short", {}, "short"),
        # Audit records are evidence: never cut, but still one line each.
        ("Storage import: " + "(1, 'bulk/file.txt'), " * 50, {"audit": True}, "Storage import: " + "(1, 'bulk/file.txt'), " * 50),
        ("line one\r\nline two", {"audit": True}, "line one\\nline two"),
    ],
    ids=["long-is-truncated", "short-is-untouched", "audit-is-never-truncated", "audit-newlines-are-escaped"],
)
def test_truncate_filter_rewrites_the_message(message, extra, expected):
    record = {"message": message, "extra": extra}

    assert truncate_filter(record) is True
    assert record["message"] == expected
