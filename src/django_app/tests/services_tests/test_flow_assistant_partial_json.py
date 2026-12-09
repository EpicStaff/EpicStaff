"""Unit tests for partial_json: try_parse_full and MessageFieldStream.

Pure string parsing — the tests themselves touch no tables.
"""

import pytest

from tables.services.flow_assistant.partial_json import MessageFieldStream, try_parse_full


@pytest.mark.parametrize(
    "buffer, expected",
    [
        (
            '{"message": "hi", "ef_tables": [], "action_message": []}',
            {"message": "hi", "ef_tables": [], "action_message": []},
        ),
        ('{"ef_tables": []}', {"ef_tables": []}),
        (
            '  ```JSON\r\n{"message": "hi", "ef_tables": [{"title": "Nodes"}]}\r\n```  \n',
            {"message": "hi", "ef_tables": [{"title": "Nodes"}]},
        ),
        (
            'Sure!\n```json\n{"message": "hi", "action_message": []}\n```\nHope this helps.',
            {"message": "hi", "action_message": []},
        ),
        (
            'Answer: {"message": "use {var} and }", "ef_tables": []} trailing',
            {"message": "use {var} and }", "ef_tables": []},
        ),
    ],
    ids=["strict", "strict-without-message", "fenced", "fenced-inside-prose", "braces-in-string"],
)
def test_reply_json_is_parsed(buffer, expected):
    assert try_parse_full(buffer) == expected


@pytest.mark.parametrize(
    "buffer",
    [
        'Here you go: {"ef_tables": []} done.',
        '```json\n{"ef_tables": []}\n```',
        'Here: {"message": null, "ef_tables": []}',
        '{"message": "Hello", "ef_tables": [',
        '```json\n{"message": "Hello", "ef_tables": [',
        '["message"]',
        "plain prose with no json at all",
    ],
    ids=[
        "prose-without-message",
        "fenced-without-message",
        "non-string-message",
        "truncated",
        "truncated-fenced",
        "not-an-object",
        "no-json",
    ],
)
def test_unusable_reply_returns_none(buffer):
    assert try_parse_full(buffer) is None


# ── MessageFieldStream: the message value decoded from a document fed in chunks ──


@pytest.mark.parametrize(
    "document, expected_message",
    [
        pytest.param('{ "message" :\n\t"hello", "ef_tables": [] }', "hello", id="plain"),
        pytest.param(r'{"message": "say \"hi\" \\ \n"}', 'say "hi" \\ \n', id="escapes"),
        pytest.param(r'{"message": "café €"}', "café €", id="unicode-escape"),
        pytest.param('{"message": "end"} "message": "again"', "end", id="text-after-closing-quote"),
        pytest.param('{"ef_tables": [], "action_message": []}', "", id="missing-key"),
        pytest.param('{"message": "unterminated \\', "unterminated ", id="dangling-backslash"),
        pytest.param(r'{"message": "unterminated \u00', "unterminated ", id="dangling-unicode-escape"),
    ],
)
def test_document_split_at_any_position_decodes_the_same_message(document, expected_message):
    for split_position in range(len(document) + 1):
        message_stream = MessageFieldStream()
        decoded = message_stream.feed(document[:split_position]) + message_stream.feed(
            document[split_position:]
        )
        assert decoded == expected_message, f"split at {split_position}"


def test_each_chunk_returns_only_its_own_part_of_the_message():
    message_stream = MessageFieldStream()

    deltas = [
        message_stream.feed(chunk)
        for chunk in ['{"mess', 'age": "he', "llo \\", 'u00e9!', '"}', ', "x": "y"}']
    ]

    assert deltas == ["", "he", "llo ", "é!", "", ""]
