"""
Shared test doubles for auditor tests. Not itself a test module (no
`test_` prefix) - pytest's default discovery never collects this file,
it's only ever imported by the real test modules.
"""

import json
import operator
import re
from datetime import datetime, timedelta, timezone

from opensearchpy import AsyncOpenSearch
from opensearchpy._async.http_aiohttp import AsyncConnection
from src.shared.models import SessionAuditEvent

_RANGE_OPERATORS = {"lt": operator.lt, "lte": operator.le, "gt": operator.gt, "gte": operator.ge}
_DAYS_AGO = re.compile(r"now-(\d+)d")


def _datetime_bound(bound: str) -> datetime:
    # The retention scope's "now-{days}d" is the only date math supported;
    # any other form fails in fromisoformat rather than silently matching.
    days_ago = _DAYS_AGO.fullmatch(bound)
    if days_ago:
        return datetime.now(timezone.utc) - timedelta(days=int(days_ago.group(1)))
    return _as_utc(datetime.fromisoformat(bound))


def _as_utc(moment: datetime) -> datetime:
    # OpenSearch reads a date without an offset as UTC.
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _range_matches(event: SessionAuditEvent, clause: dict) -> bool:
    (field, bounds), = clause["range"].items()
    actual = getattr(event, field, None)
    if actual is None:
        return False
    for op, bound in bounds.items():
        # Datetime fields arrive as isoformat strings or "now-{days}d" in the clause.
        if isinstance(actual, datetime):
            actual = _as_utc(actual)
            bound = _datetime_bound(bound)
        if not _RANGE_OPERATORS[op](actual, bound):
            return False
    return True


def _field_value(event: SessionAuditEvent, field: str):
    # A dotted path such as "details.message_type" is a flat_object sub-key.
    if "." in field:
        root, key = field.split(".", 1)
        return (getattr(event, root, None) or {}).get(key)
    return getattr(event, field, None)


def _clause_matches(event: SessionAuditEvent, clause: dict) -> bool:
    if "term" in clause:
        (field, value), = clause["term"].items()
        return _field_value(event, field) == value
    if "terms" in clause:
        (field, values), = clause["terms"].items()
        return _field_value(event, field) in values
    if "range" in clause:
        return _range_matches(event, clause)
    # bool/wildcard/etc. clauses aren't exercised by the current tests built
    # on this fake - treat as always-matching rather than trying to fully
    # reimplement the compiler's semantics here. KNOWN LIMITATION: a test
    # whose correctness depends on one of those clauses would pass even if
    # the clause were wrong, unless _clause_matches is extended first.
    return True


class InMemoryFakeRepository:
    """Stands in for SessionAuditRepository - evaluates the compiled
    `{"bool": {"filter": [...]}}` query against an in-memory event list.
    Real enough to drive match_scope's ancestors/children/rows_before/
    full_session_history follow-up queries (simple term/terms/range
    lookups), without needing real OpenSearch.

    Paginates like the real repository: a `cursor` is just the string form
    of an offset into the sorted match list, and a page hands back a
    non-None `next_cursor` whenever more matches remain past `size`. Every
    test that only ever seeds fewer rows than `size` still sees the old
    single-page behavior (`cursor=None` immediately) for free - pagination
    only kicks in once a test actually seeds more rows than one page.

    Returns fresh `model_copy()` instances on every query, never the
    stored objects themselves - this mirrors real deserialization (each
    OpenSearch round-trip produces brand-new SessionAuditEvent instances).
    mark_filter_matched itself only ever compares by `.id` against a plain
    `set[str]` (never object identity), so returning copies isn't needed to
    make that comparison correct - it's here so a full_session_history test
    reusing this fake looks like the real repository boundary (id survives
    the round-trip, the object itself doesn't) rather than silently relying
    on the same instance being reused end to end.
    """

    def __init__(self, events: list[SessionAuditEvent]):
        self._events = events

    def _matching(self, query: dict) -> list[SessionAuditEvent]:
        clauses = query["bool"]["filter"]
        return [e for e in self._events if all(_clause_matches(e, c) for c in clauses)]

    async def query(self, query: dict, cursor: str | None = None, size: int = 50):
        matches = self._matching(query)
        matches.sort(key=lambda e: (e.event_time, e.id), reverse=True)

        offset = int(cursor) if cursor is not None else 0
        page = matches[offset : offset + size]
        next_offset = offset + size
        next_cursor = str(next_offset) if next_offset < len(matches) else None

        return [e.model_copy(deep=True) for e in page], next_cursor

    async def distinct_values(self, query: dict, field: str, limit: int) -> list[str]:
        values = {getattr(event, field, None) for event in self._matching(query)}
        return sorted(value for value in values if value)[:limit]


def build_recording_opensearch_client() -> tuple[AsyncOpenSearch, dict[str, dict]]:
    """A real AsyncOpenSearch client whose only connection records each bulk
    request instead of sending it, and answers that every document was indexed.

    The client's own serializer and body encoding still run, so a document the
    real cluster could never receive (one holding a lone surrogate, say) fails
    here exactly as it does in production. Returns the client and a dict that
    fills with each indexed `_source`, keyed by document id.
    """
    indexed_sources: dict[str, dict] = {}

    class _RecordingConnection(AsyncConnection):
        async def perform_request(
            self, method, url, params=None, body=None, timeout=None, ignore=(), headers=None
        ):
            lines = [json.loads(line) for line in body.decode("utf-8").splitlines() if line]
            items = []
            for action_line, source in zip(lines[::2], lines[1::2], strict=True):
                document_id = action_line["index"]["_id"]
                indexed_sources[document_id] = source
                items.append({"index": {"_id": document_id, "status": 201}})
            return 200, {}, json.dumps({"took": 1, "errors": False, "items": items})

        async def close(self):
            pass

    client = AsyncOpenSearch(
        hosts=[{"host": "opensearch.test", "port": 9200}],
        connection_class=_RecordingConnection,
    )
    return client, indexed_sources
