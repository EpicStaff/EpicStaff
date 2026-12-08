"""Naive RAG chunkers and their settings: each chunker on a small document, and the refusals.

One collection holds a small document per format (text, Markdown, JSON, CSV, HTML). A chunker is
selected on the document's config (`PUT .../document-configs/<id>/`), the document is chunked
for a preview (`POST .../process-chunking/`) and the preview read back (`GET .../chunks/`).
No embedding is involved, so the expectations are exact: the token chunker's windows and
overlaps, the character chunker's size and regex split, one chunk per Markdown or HTML section,
JSON objects that stay valid and together hold every key, CSV rows grouped under the header.

Invalid settings (overlap above half the size, out-of-range or negative numbers, an unknown
strategy, a strategy the file type does not allow, malformed chunker parameters) are refused
with 400 naming the field, by the config update and by the preview alike, and change nothing.
"""

import json

import pytest

from fixtures.llm import Quickstart
from helpers.api import ApiClient
from helpers.knowledge import (
    NaiveCollection,
    create_naive_collection,
    document_config_path,
    preview_chunks,
    read_document_config,
    set_chunking,
)

WORDS_FILE = "words.txt"
PARAGRAPHS_FILE = "paragraphs.txt"
MARKDOWN_FILE = "notes.md"
JSON_FILE = "data.json"
CSV_FILE = "table.csv"
HTML_FILE = "page.html"

WORDS_TEXT = " ".join(f"word{number}" for number in range(40))
PARAGRAPHS = ["alpha one two", "beta three four", "gamma five six"]
PARAGRAPHS_TEXT = "\n\n".join(PARAGRAPHS)
MARKDOWN_SECTIONS = {"Alpha": "alpha body text", "Beta": "beta body text", "Gamma": "gamma body text"}
MARKDOWN_TEXT = "\n\n".join(f"# {title}\n{body}" for title, body in MARKDOWN_SECTIONS.items()) + "\n"
JSON_OBJECT = {f"item_{number}": f"value text number {number} for the chunker" for number in range(10)}
CSV_HEADER = "id,name"
CSV_ROWS = ["1,a", "2,b", "3,c", "4,d", "5,e"]
CSV_TEXT = "\n".join([CSV_HEADER, *CSV_ROWS]) + "\n"
HTML_SECTIONS = {"Alpha": "alpha paragraph text", "Beta": "beta paragraph text"}
HTML_TEXT = (
    "<html><body>"
    + "".join(f"<h1>{title}</h1><p>{body}</p>" for title, body in HTML_SECTIONS.items())
    + "</body></html>"
)

DOCUMENTS = {
    WORDS_FILE: WORDS_TEXT,
    PARAGRAPHS_FILE: PARAGRAPHS_TEXT,
    MARKDOWN_FILE: MARKDOWN_TEXT,
    JSON_FILE: json.dumps(JSON_OBJECT),
    CSV_FILE: CSV_TEXT,
    HTML_FILE: HTML_TEXT,
}

# The service's chunking limits (django_app tables/constants/knowledge_constants.py).
MIN_CHUNK_SIZE = 20
MAX_CHUNK_SIZE = 8000
MAX_CHUNK_OVERLAP = 1000


@pytest.fixture(scope="module")
def chunk_collection(user_client: ApiClient, quickstart: Quickstart) -> NaiveCollection:
    return create_naive_collection(
        user_client,
        quickstart.embedding_config_id,
        {name: text.encode() for name, text in DOCUMENTS.items()},
        name_prefix="e2e-chunkers",
    )


def chunk_document(
    client: ApiClient,
    collection: NaiveCollection,
    file_name: str,
    strategy: str,
    size: int,
    overlap: int,
    additional_params: dict | None = None,
) -> dict:
    """Select a chunker on the document's config, preview it and check the preview is stored."""
    config_id = collection.config_ids[file_name]
    config = set_chunking(client, collection.rag_id, config_id, strategy, size, overlap, additional_params)
    assert (config["chunk_strategy"], config["chunk_size"], config["chunk_overlap"]) == (strategy, size, overlap)
    preview = preview_chunks(client, collection.rag_id, config_id, config)
    assert preview["total_chunks"] == preview["chunk_count"] == len(preview["chunks"]), preview
    return preview


def chunk_texts(preview: dict) -> list[str]:
    return [chunk["text"] for chunk in preview["chunks"]]


def test_token_chunker_cuts_equal_windows_with_the_overlap(
    user_client: ApiClient, chunk_collection: NaiveCollection
) -> None:
    size, overlap = 20, 5
    preview = chunk_document(user_client, chunk_collection, WORDS_FILE, "token", size, overlap)

    chunks = preview["chunks"]
    # 40 words are 80 tokens; a window of 20 tokens advances by 15.
    assert len(chunks) == 5, chunk_texts(preview)
    assert [chunk["token_count"] for chunk in chunks] == [size] * 5
    assert chunks[0]["overlap_start_index"] is None and chunks[-1]["overlap_end_index"] is None
    for previous, following in zip(chunks, chunks[1:], strict=False):
        shared = previous["overlap_end_index"]
        assert shared and shared == following["overlap_start_index"], (previous, following)
        assert previous["text"][-shared:] == following["text"][:shared]
    # Every chunk is a slice of the document: without the overlaps the chunks give it back.
    rebuilt = chunks[0]["text"] + "".join(chunk["text"][chunk["overlap_start_index"] :] for chunk in chunks[1:])
    assert rebuilt == WORDS_TEXT


def test_character_chunker_cuts_chunks_of_the_size(user_client: ApiClient, chunk_collection: NaiveCollection) -> None:
    preview = chunk_document(user_client, chunk_collection, PARAGRAPHS_FILE, "character", 20, 0)

    texts = chunk_texts(preview)
    assert texts == [PARAGRAPHS_TEXT[offset : offset + 20] for offset in range(0, len(PARAGRAPHS_TEXT), 20)]


def test_character_chunker_splits_on_its_regex(user_client: ApiClient, chunk_collection: NaiveCollection) -> None:
    preview = chunk_document(
        user_client, chunk_collection, PARAGRAPHS_FILE, "character", 20, 0, {"character": {"regex": "\n\n"}}
    )

    assert chunk_texts(preview) == PARAGRAPHS


def test_markdown_chunker_cuts_one_chunk_per_section(user_client: ApiClient, chunk_collection: NaiveCollection) -> None:
    preview = chunk_document(
        user_client, chunk_collection, MARKDOWN_FILE, "markdown", 200, 0, {"markdown": {"headers_to_split_on": ["#"]}}
    )

    assert chunk_texts(preview) == [f"# {title}\n{body}" for title, body in MARKDOWN_SECTIONS.items()]


def test_markdown_chunker_without_headers_keeps_a_small_document_whole(
    user_client: ApiClient, chunk_collection: NaiveCollection
) -> None:
    # The document's settings are kept between previews, so the headers are cleared explicitly.
    preview = chunk_document(
        user_client, chunk_collection, MARKDOWN_FILE, "markdown", 200, 0, {"markdown": {"headers_to_split_on": []}}
    )

    [chunk] = chunk_texts(preview)
    assert all(title in chunk and body in chunk for title, body in MARKDOWN_SECTIONS.items())


def test_json_chunker_splits_objects_without_losing_keys(
    user_client: ApiClient, chunk_collection: NaiveCollection
) -> None:
    size = 100
    preview = chunk_document(user_client, chunk_collection, JSON_FILE, "json", size, 0)

    parsed = [json.loads(text) for text in chunk_texts(preview)]
    assert len(parsed) > 1, preview
    assert all(len(text) <= size for text in chunk_texts(preview))
    assert {key: value for part in parsed for key, value in part.items()} == JSON_OBJECT


def test_csv_chunker_groups_rows_under_the_header(user_client: ApiClient, chunk_collection: NaiveCollection) -> None:
    preview = chunk_document(
        user_client, chunk_collection, CSV_FILE, "csv", 100, 0, {"csv": {"rows_in_chunk": 2, "headers_level": 1}}
    )

    # Five rows, two per chunk: 2 + 2 + 1. Each chunk repeats the header line.
    assert [text.split("\n\n", 1)[1] for text in chunk_texts(preview)] == [
        f"{CSV_HEADER}\n1,a\n2,b",
        f"{CSV_HEADER}\n3,c\n4,d",
        f"{CSV_HEADER}\n5,e",
    ]


def test_html_chunker_cuts_one_chunk_per_header(user_client: ApiClient, chunk_collection: NaiveCollection) -> None:
    preview = chunk_document(
        user_client, chunk_collection, HTML_FILE, "html", 200, 0, {"html": {"headers_to_split_on": ["h1"]}}
    )

    texts = chunk_texts(preview)
    assert len(texts) == len(HTML_SECTIONS), texts
    for text, (title, body) in zip(texts, HTML_SECTIONS.items(), strict=True):
        assert title in text and body in text
        assert not any(other_body in text for other_body in HTML_SECTIONS.values() if other_body != body)


def test_preview_is_replaced_by_the_next_one(user_client: ApiClient, chunk_collection: NaiveCollection) -> None:
    # The document's settings are kept between previews: a pattern that never matches leaves plain
    # 20-character chunks, unlike the paragraph split below.
    whole = chunk_document(
        user_client, chunk_collection, PARAGRAPHS_FILE, "character", 20, 0, {"character": {"regex": "@@never@@"}}
    )
    split = chunk_document(
        user_client, chunk_collection, PARAGRAPHS_FILE, "character", 20, 0, {"character": {"regex": "\n\n"}}
    )

    assert chunk_texts(whole) != chunk_texts(split)
    assert chunk_texts(split) == PARAGRAPHS


def refusal_names_field(response, field: str) -> bool:
    """Whether a 400 names `field`: in its `errors` list (service rules) or its message (field validation)."""
    body = response.json()
    errors = body.get("errors")
    if isinstance(errors, list):
        return field in {error["field"] for error in errors}
    return field in body.get("message", "")


# (settings sent, the field the refusal must name)
REFUSED_SETTINGS = [
    pytest.param({"chunk_size": 100, "chunk_overlap": 100}, "chunk_overlap", id="overlap-equals-size"),
    pytest.param({"chunk_size": 100, "chunk_overlap": 150}, "chunk_overlap", id="overlap-above-size"),
    pytest.param({"chunk_size": 100, "chunk_overlap": 51}, "chunk_overlap", id="overlap-above-half-the-size"),
    pytest.param({"chunk_size": 100, "chunk_overlap": -1}, "chunk_overlap", id="negative-overlap"),
    pytest.param(
        {"chunk_size": 100, "chunk_overlap": MAX_CHUNK_OVERLAP + 1}, "chunk_overlap", id="overlap-above-limit"
    ),
    pytest.param({"chunk_size": -100, "chunk_overlap": 0}, "chunk_size", id="negative-size"),
    pytest.param({"chunk_size": MIN_CHUNK_SIZE - 1, "chunk_overlap": 0}, "chunk_size", id="size-below-minimum"),
    pytest.param({"chunk_size": MAX_CHUNK_SIZE + 1, "chunk_overlap": 0}, "chunk_size", id="size-above-maximum"),
    pytest.param(
        {"chunk_strategy": "semantic", "chunk_size": 100, "chunk_overlap": 0}, "chunk_strategy", id="unknown-strategy"
    ),
    pytest.param(
        {"chunk_strategy": "csv", "chunk_size": 100, "chunk_overlap": 0}, "chunk_strategy", id="strategy-not-for-text"
    ),
    pytest.param(
        {"chunk_size": 100, "chunk_overlap": 0, "additional_params": {"csv": {"rows_in_chunk": 0}}},
        "additional_params.csv.rows_in_chunk",
        id="zero-rows-in-chunk",
    ),
    pytest.param(
        {"chunk_size": 100, "chunk_overlap": 0, "additional_params": {"character": {"regex": 5}}},
        "additional_params.character.regex",
        id="regex-not-a-string",
    ),
]


@pytest.mark.parametrize(("settings", "field"), REFUSED_SETTINGS)
def test_invalid_settings_are_refused_on_update_and_change_nothing(
    user_client: ApiClient, chunk_collection: NaiveCollection, settings: dict, field: str
) -> None:
    rag_id = chunk_collection.rag_id
    config_id = chunk_collection.config_ids[WORDS_FILE]
    before = read_document_config(user_client, rag_id, config_id)
    body = {"chunk_strategy": "token", **settings}

    response = user_client.put(document_config_path(rag_id, config_id), json=body, expect=400)

    assert refusal_names_field(response, field), response.text
    assert read_document_config(user_client, rag_id, config_id) == before


@pytest.mark.parametrize(("settings", "field"), REFUSED_SETTINGS)
def test_invalid_settings_are_refused_by_the_preview(
    user_client: ApiClient, chunk_collection: NaiveCollection, settings: dict, field: str
) -> None:
    rag_id = chunk_collection.rag_id
    config_id = chunk_collection.config_ids[WORDS_FILE]
    body = {"chunk_strategy": "token", "additional_params": {}, **settings}

    response = user_client.post(f"{document_config_path(rag_id, config_id)}process-chunking/", json=body, expect=400)

    assert refusal_names_field(response, field), response.text


def test_overlap_of_exactly_half_the_size_is_accepted(
    user_client: ApiClient, chunk_collection: NaiveCollection
) -> None:
    config = set_chunking(
        user_client, chunk_collection.rag_id, chunk_collection.config_ids[WORDS_FILE], "token", 100, 50
    )

    assert (config["chunk_size"], config["chunk_overlap"]) == (100, 50)
