"""
Unit tests for OpenSearchAuditRepository against a mocked OpenSearch
client (no live cluster needed - see test_search_integration.py for the
real-cluster equivalents, skipped automatically when unreachable).
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.domains.sessions.index import SESSIONS_INDEX
from app.domains.user_actions.index import USER_ACTIONS_INDEX
from app.repositories.opensearch_repository import OpenSearchAuditRepository
from src.shared.models import SessionAuditEvent, UserActionEvent
from tests._fakes import build_recording_opensearch_client


def _hit(_id: str, source: dict, sort: list | None = None) -> dict:
    return {"_id": _id, "_source": source, "sort": sort or [1, _id]}


class _FakeOpenSearchClient:
    def __init__(self, hits: list[dict], aggregations: dict | None = None):
        self._hits = hits
        self._aggregations = aggregations
        self.last_body: dict | None = None
        self.searched_indices: list[str] = []

    async def search(self, index: str, body: dict) -> dict:
        self.last_body = body
        self.searched_indices.append(index)
        response = {"hits": {"hits": self._hits}}
        if self._aggregations is not None:
            response["aggregations"] = self._aggregations
        return response


_VALID_SOURCE = {
    "id": "evt-good",
    "org_id": 1,
    "kind": "event",
    "parent_id": "",
    "session_id": 1,
    "name": "",
    "status": "completed",
    "event_time": datetime.now(timezone.utc).isoformat(),
}


@pytest.mark.asyncio
async def test_malformed_document_is_skipped_without_breaking_the_page_or_pagination():
    """A `status` outside the SessionAuditEvent Literal (a legacy or hand-written
    value) must not 500 the whole page - the row is skipped, the rest come back."""
    bad_source = dict(_VALID_SOURCE, id="evt-bad", status="warning")
    client = _FakeOpenSearchClient(
        [_hit("evt-good", _VALID_SOURCE), _hit("evt-bad", bad_source)]
    )
    repository = OpenSearchAuditRepository(client, SESSIONS_INDEX, SessionAuditEvent)

    events, next_cursor = await repository.query({"bool": {"filter": []}}, cursor=None, size=2)

    assert [e.id for e in events] == ["evt-good"]
    # The cursor follows the raw hits, so a skipped row does not end pagination early.
    assert next_cursor is not None


@pytest.mark.asyncio
async def test_query_disables_exact_total_hit_tracking():
    """Pagination here is search_after/next_cursor-based and the API
    response never exposes a hit count - exact total tracking would force
    OpenSearch to visit every matching document (worst case on broad
    negation queries) just to produce a number nobody reads."""
    client = _FakeOpenSearchClient([_hit("evt-good", _VALID_SOURCE)])
    repository = OpenSearchAuditRepository(client, SESSIONS_INDEX, SessionAuditEvent)

    await repository.query({"bool": {"filter": []}}, cursor=None, size=50)

    assert client.last_body["track_total_hits"] is False


@pytest.mark.asyncio
async def test_query_with_no_hits_and_size_zero_does_not_raise():
    client = _FakeOpenSearchClient([])
    repository = OpenSearchAuditRepository(client, SESSIONS_INDEX, SessionAuditEvent)

    events, next_cursor = await repository.query({"bool": {"filter": []}}, cursor=None, size=0)

    assert events == []
    assert next_cursor is None


@pytest.mark.asyncio
async def test_written_document_keeps_the_events_retention_days(monkeypatch):
    indexed_sources: list[dict] = []

    async def recording_bulk(client, actions, raise_on_error):
        indexed_sources.extend(action["_source"] for action in actions)
        return len(indexed_sources), []

    monkeypatch.setattr("app.repositories.opensearch_repository.async_bulk", recording_bulk)
    repository = OpenSearchAuditRepository(
        _FakeOpenSearchClient([]), SESSIONS_INDEX, SessionAuditEvent
    )
    event = SessionAuditEvent(
        id="evt-tiered", org_id=1, session_id=1, kind="event",
        event_time=datetime.now(timezone.utc), retention_days=90,
    )

    assert await repository.write_batch([event]) is None
    assert [source["retention_days"] for source in indexed_sources] == [90]


@pytest.mark.asyncio
async def test_search_reads_the_pattern():
    client = _FakeOpenSearchClient([_hit("evt-good", _VALID_SOURCE)])
    repository = OpenSearchAuditRepository(client, SESSIONS_INDEX, SessionAuditEvent)

    await repository.query({"bool": {"filter": []}}, cursor=None, size=50)

    assert client.searched_indices == ["audit_events-*"]


@pytest.mark.asyncio
async def test_write_batch_routes_each_event_to_its_index(monkeypatch):
    received_at = datetime(2026, 10, 31, 23, 59, 30, tzinfo=timezone.utc)
    index_by_id: dict[str, str] = {}
    record_time_by_id: dict[str, str] = {}

    async def recording_bulk(client, actions, raise_on_error):
        for action in actions:
            index_by_id[action["_id"]] = action["_index"]
            record_time_by_id[action["_id"]] = action["_source"]["record_time"]
        return len(index_by_id), []

    monkeypatch.setattr("app.repositories.opensearch_repository.async_bulk", recording_bulk)
    repository = OpenSearchAuditRepository(
        _FakeOpenSearchClient([]), SESSIONS_INDEX, SessionAuditEvent, clock=lambda: received_at
    )
    skewed_event_time = received_at + timedelta(days=61)
    events = [
        SessionAuditEvent(
            id=event_id, org_id=1, session_id=1, kind="event",
            event_time=skewed_event_time, retention_days=retention_days,
        )
        for event_id, retention_days in [("evt-30", 30), ("evt-forever", 0), ("evt-365", 365)]
    ]

    assert await repository.write_batch(events) is None
    assert index_by_id == {
        "evt-30": "audit_events-30d-2026.10",
        "evt-forever": "audit_events-unlimited-2026.10",
        "evt-365": "audit_events-365d-2026.10",
    }
    assert set(record_time_by_id.values()) == {"2026-10-31T23:59:30Z"}


@pytest.mark.asyncio
async def test_distinct_values_is_one_key_ordered_terms_aggregation_without_hits():
    buckets = [{"key": "agent", "doc_count": 4}, {"key": "flow", "doc_count": 9}]
    client = _FakeOpenSearchClient([], aggregations={"values": {"buckets": buckets}})
    repository = OpenSearchAuditRepository(client, USER_ACTIONS_INDEX, UserActionEvent)
    scope = {"bool": {"filter": [{"term": {"org_id": 1}}]}}

    values = await repository.distinct_values(scope, "target_type", 200)

    assert values == ["agent", "flow"]
    assert client.searched_indices == ["audit_user_actions-*"]
    assert client.last_body["query"] == scope
    assert client.last_body["size"] == 0
    assert client.last_body["aggs"]["values"]["terms"] == {
        "field": "target_type",
        "size": 200,
        "order": {"_key": "asc"},
        "exclude": [""],
    }


# OpenSearch indexes each string leaf of a flat_object field as one keyword
# term "<field>.<dotted.path>=<value>", and refuses a document whose term is
# longer than Lucene's limit (measured on 2.19.1). The whole document is lost.
_TERM_LIMIT_BYTES = 32766


def _term_bytes(path: str, value: str) -> int:
    return len(f"{path}={value}".encode("utf-8"))


def _split_kept_prefix(value: str, repeated: str) -> tuple[int, str]:
    """Split a shortened value into how many `repeated` characters were kept
    and the marker text that follows them."""
    marker = value.lstrip(repeated)
    return len(value) - len(marker), marker


def _session_event(event_id: str, **fields) -> SessionAuditEvent:
    return SessionAuditEvent(
        id=event_id, org_id=1, session_id=1, kind="event",
        event_time=datetime.now(timezone.utc), **fields,
    )


async def _write_and_collect(index, model, events) -> dict[str, dict]:
    client, indexed_sources = build_recording_opensearch_client()
    repository = OpenSearchAuditRepository(client, index, model)
    assert await repository.write_batch(events) is None
    return indexed_sources


@pytest.mark.parametrize("field", ["input", "output", "details"])
@pytest.mark.asyncio
async def test_value_longer_than_the_index_term_limit_is_shortened_with_marker(field):
    """An agent's llm_request easily passes 32 KB; the document must still be
    indexed, its value cut to fit and visibly marked with the original size."""
    event = _session_event("evt-long", **{field: {"llm_request": "x" * 40000}})

    indexed_sources = await _write_and_collect(SESSIONS_INDEX, SessionAuditEvent, [event])

    value = indexed_sources["evt-long"][field]["llm_request"]
    assert _term_bytes(f"{field}.llm_request", value) <= _TERM_LIMIT_BYTES
    kept, marker = _split_kept_prefix(value, "x")
    assert kept > 30000
    assert "40000" in marker


@pytest.mark.asyncio
async def test_multibyte_value_is_cut_on_a_character_boundary():
    event = _session_event("evt-cyrillic", details={"text": "я" * 20000})

    indexed_sources = await _write_and_collect(SESSIONS_INDEX, SessionAuditEvent, [event])

    value = indexed_sources["evt-cyrillic"]["details"]["text"]
    assert _term_bytes("details.text", value) <= _TERM_LIMIT_BYTES
    kept, marker = _split_kept_prefix(value, "я")
    assert kept > 15000
    assert "40000" in marker
    assert "�" not in value


@pytest.mark.asyncio
async def test_long_values_inside_lists_and_nested_paths_are_shortened():
    """Each list element is its own term, under the list's path."""
    event = _session_event(
        "evt-nested",
        output={"messages": ["x" * 40000, "short"]},
        details={"request": {"body": "x" * 40000}},
    )

    indexed_sources = await _write_and_collect(SESSIONS_INDEX, SessionAuditEvent, [event])

    source = indexed_sources["evt-nested"]
    long_message, short_message = source["output"]["messages"]
    assert _term_bytes("output.messages", long_message) <= _TERM_LIMIT_BYTES
    assert "40000" in _split_kept_prefix(long_message, "x")[1]
    assert short_message == "short"
    body = source["details"]["request"]["body"]
    assert _term_bytes("details.request.body", body) <= _TERM_LIMIT_BYTES
    assert "40000" in _split_kept_prefix(body, "x")[1]


def _leaf_terms(value, path: str):
    """Yield (path, value) for every string leaf the way flat_object indexes
    it: keys join the path with dots, list elements share their list's path."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaf_terms(item, f"{path}.{key}")
    elif isinstance(value, list):
        for item in value:
            yield from _leaf_terms(item, path)
    elif isinstance(value, str):
        yield path, value


@pytest.mark.asyncio
async def test_deeply_nested_long_keys_keep_every_term_within_the_limit():
    """Long keys nested deep enough add up to a path past the term limit on
    their own; the document must still be indexed with every term fitting,
    and the object that no longer fits replaced by a visible marker."""
    details: dict = {"leaf": "x" * 40000}
    for level in range(60):
        details = {f"{level:03d}" + "k" * 997: details}
    event = _session_event("evt-deep", details=details)

    indexed_sources = await _write_and_collect(SESSIONS_INDEX, SessionAuditEvent, [event])

    terms = list(_leaf_terms(indexed_sources["evt-deep"]["details"], "details"))
    assert len(terms) == 1
    path, value = terms[0]
    assert _term_bytes(path, value) <= _TERM_LIMIT_BYTES
    assert "truncated" in value
    assert not value.startswith("x")


@pytest.mark.asyncio
async def test_value_within_the_limit_is_left_unchanged():
    details = {"prompt": "x" * 32000, "tokens": 5, "tags": ["a", "b"], "nested": {"k": "v"}}
    event = _session_event("evt-fits", details=details, input={"query": "y" * 1000})

    indexed_sources = await _write_and_collect(SESSIONS_INDEX, SessionAuditEvent, [event])

    assert indexed_sources["evt-fits"]["details"] == details
    assert indexed_sources["evt-fits"]["input"] == {"query": "y" * 1000}


@pytest.mark.asyncio
async def test_user_actions_documents_are_not_truncated():
    """user_actions has no flat_object field, so no value is cut; lone
    surrogates are still cleaned so the write succeeds."""
    event = UserActionEvent(
        id="act-1", org_id=1, event_time=datetime.now(timezone.utc),
        actor_user_id=1, actor_email="a@example.com", action="update",
        target_name="x" * 40000, previous_name="old" + chr(0xD800),
    )

    indexed_sources = await _write_and_collect(USER_ACTIONS_INDEX, UserActionEvent, [event])

    assert indexed_sources["act-1"]["target_name"] == "x" * 40000
    assert indexed_sources["act-1"]["previous_name"] == "old�"
