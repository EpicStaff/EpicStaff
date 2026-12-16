from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from opensearchpy.exceptions import ConnectionError as OpenSearchConnectionError
from opensearchpy.exceptions import RequestError as OpenSearchRequestError

from app.controllers.query_routes import build_search_router
from app.domains.base import MissingScopeError
from app.domains.sessions.domain import SESSIONS
from app.main import register_exception_handlers
from src.shared.models import SessionAuditEvent
from tests._auth import auth
from tests._fakes import InMemoryFakeRepository

pytestmark = pytest.mark.asyncio

ORG_ID = 7
NOW = datetime.now(timezone.utc)
SEARCH_PATH = "/api/audit/sessions/search"
FAILED_STATUS_FILTER = {"filters": {"field": "status", "op": "equals", "value": "failed"}}


def _error_body(error_type: str, code: str, detail: str, attr: str | None = None) -> dict:
    return {
        "type": error_type,
        "errors": [{"code": code, "detail": detail, "attr": attr, "context": None}],
    }


class RaisingRepository:
    """Stands in for the OpenSearch repository, failing the way OpenSearch does."""

    def __init__(self, exc: Exception):
        self._exc = exc

    async def query(self, compiled_query, cursor=None, size=50):
        raise self._exc


def _client(repository) -> AsyncClient:
    app = FastAPI()
    app.include_router(build_search_router(SESSIONS))
    register_exception_handlers(app)
    app.state.repositories = {SESSIONS.name: repository}
    # Starlette re-raises an unhandled error after answering 500; the answer is what is tested.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    return AsyncClient(transport=transport, base_url="http://test", headers=auth())


def _opensearch_error(error: dict) -> OpenSearchRequestError:
    return OpenSearchRequestError(400, error["type"], {"error": error, "status": 400})


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_body", "must_not_leak"),
    [
        (
            {
                "root_cause": [{"type": "search_phase_execution_exception", "reason": "all shards failed"}],
                "type": "search_phase_execution_exception",
                "reason": "all shards failed",
                "caused_by": {
                    "type": "illegal_argument_exception",
                    "reason": "failed to parse date field [2026.09.09] with format "
                    "[strict_date_optional_time||epoch_millis]",
                },
            },
            400,
            _error_body(
                "client_error",
                "invalid_query",
                "failed to parse date field [2026.09.09] with format "
                "[strict_date_optional_time||epoch_millis]",
            ),
            "search_phase_execution_exception",
        ),
        (
            {
                "root_cause": [{"type": "parse_exception", "reason": "root cause reason"}],
                "type": "parse_exception",
                "reason": "top level reason",
            },
            400,
            _error_body("client_error", "invalid_query", "root cause reason"),
            "top level reason",
        ),
        (
            {
                "root_cause": [{"type": "query_shard_exception", "reason": "failed to create query"}],
                "type": "search_phase_execution_exception",
                "reason": "all shards failed",
                "caused_by": {"type": "number_format_exception", "reason": 'For input string: "abc"'},
            },
            400,
            _error_body("client_error", "invalid_query", 'For input string: "abc"'),
            "query_shard_exception",
        ),
        (
            # A malformed DSL body is this service's own compiler's fault, not the
            # caller's - even when OpenSearch nests an illegal_argument_exception.
            {
                "root_cause": [{"type": "parsing_exception", "reason": "unknown query [wildcrd]"}],
                "type": "x_content_parse_exception",
                "reason": "[1:10] [bool] failed to parse field [filter]",
                "caused_by": {"type": "illegal_argument_exception", "reason": "internal detail"},
            },
            500,
            _error_body("server_error", "unknown", "Internal server error."),
            "internal detail",
        ),
    ],
    ids=[
        "bad-date-reports-the-caused-by-reason",
        "falls-back-to-the-root-cause",
        "bad-number-from-the-client",
        "own-dsl-error-is-a-500",
    ],
)
async def test_opensearch_rejection_is_reported_without_leaking_internals(
    error, expected_status, expected_body, must_not_leak
):
    async with _client(RaisingRepository(_opensearch_error(error))) as client:
        response = await client.post(SEARCH_PATH, json=FAILED_STATUS_FILTER)

    assert response.status_code == expected_status
    assert response.json() == expected_body
    assert must_not_leak not in response.text


async def test_opensearch_error_without_a_body_is_a_500_without_leaking():
    """Nothing ties the failure to the caller's input, so it is not blamed on them."""
    async with _client(RaisingRepository(OpenSearchRequestError(400, "some_error", None))) as client:
        response = await client.post(SEARCH_PATH, json=FAILED_STATUS_FILTER)

    assert response.status_code == 500
    assert response.json() == _error_body("server_error", "unknown", "Internal server error.")
    assert "some_error" not in response.text


async def test_unreachable_opensearch_is_a_503_without_the_connection_error():
    unreachable = OpenSearchConnectionError(
        "N/A", "connect to opensearch:9200 refused", OSError("Connection refused")
    )

    async with _client(RaisingRepository(unreachable)) as client:
        response = await client.post(SEARCH_PATH, json=FAILED_STATUS_FILTER)

    assert response.status_code == 503
    assert response.json() == _error_body(
        "server_error", "search_unavailable", "Audit search backend is temporarily unavailable."
    )
    assert "opensearch:9200" not in response.text


async def test_missing_org_scope_is_a_500_without_the_error_text():
    unscoped = MissingScopeError("Refusing to compile an audit query with no org_id scope.")

    async with _client(RaisingRepository(unscoped)) as client:
        response = await client.post(SEARCH_PATH, json=FAILED_STATUS_FILTER)

    assert response.status_code == 500
    assert response.json() == _error_body("server_error", "unknown", "Internal server error.")
    assert "org_id" not in response.text


@pytest.mark.parametrize(
    ("body", "expected_detail"),
    [
        (
            {"filters": {"field": "no_such_field", "op": "equals", "value": "x"}},
            "filters: 'no_such_field' is not a known filterable field",
        ),
        ({"query": "   "}, "Empty query"),
    ],
    ids=["unknown-field-in-filters", "unparseable-query"],
)
async def test_invalid_filter_is_a_400_invalid_filter(body, expected_detail):
    async with _client(InMemoryFakeRepository(_tree_events())) as client:
        response = await client.post(SEARCH_PATH, json=body)

    assert response.status_code == 400
    assert response.json() == _error_body("client_error", "invalid_filter", expected_detail)


def _filters_nested(depth: int) -> dict:
    node = {"field": "status", "op": "equals", "value": "failed"}
    for _ in range(depth - 1):
        node = {"op": "not", "child": node}
    return node


@pytest.mark.parametrize(
    "body",
    [
        {"query": "(" * 300 + "status = failed" + ")" * 300},
        {"filters": _filters_nested(40)},
    ],
    ids=["query-300-parentheses-deep", "filters-40-levels-deep"],
)
async def test_too_deeply_nested_filter_is_a_400_invalid_filter(body):
    async with _client(InMemoryFakeRepository(_tree_events())) as client:
        response = await client.post(SEARCH_PATH, json=body)

    assert response.status_code == 400
    assert [error["code"] for error in response.json()["errors"]] == ["invalid_filter"]


def _tree_events() -> list[SessionAuditEvent]:
    """A session tree (session -> node -> event) plus another session's event."""
    return [
        SessionAuditEvent(
            id="sess-1", parent_id="", session_id=100, kind="session",
            status="failed", event_time=NOW, org_id=ORG_ID,
        ),
        SessionAuditEvent(
            id="node-1", parent_id="sess-1", session_id=100, kind="node",
            status="failed", event_time=NOW + timedelta(seconds=1), org_id=ORG_ID,
        ),
        SessionAuditEvent(
            id="evt-1", parent_id="node-1", session_id=100, kind="event",
            status="failed", event_time=NOW + timedelta(seconds=2), org_id=ORG_ID,
        ),
        SessionAuditEvent(
            id="evt-other", parent_id="", session_id=200, kind="event",
            status="failed", event_time=NOW, org_id=ORG_ID,
        ),
    ]


async def _search(events, body) -> dict[str, bool]:
    """Search over `events`; returns each returned row's filter_matched flag by id."""
    async with _client(InMemoryFakeRepository(events)) as client:
        response = await client.post(SEARCH_PATH, json=body)
    assert response.status_code == 200
    return {item["id"]: item["filter_matched"] for item in response.json()["items"]}


async def test_search_never_returns_another_orgs_events():
    """The org scope comes from the token: an event of org 999 matching the filter
    stays out only if the token's org_id was compiled into the query."""
    other_org_event = SessionAuditEvent(
        id="evt-other-org", parent_id="", session_id=100, kind="event",
        status="failed", event_time=NOW, org_id=999,
    )

    found = await _search(
        _tree_events() + [other_org_event],
        {"filters": {"field": "session_id", "op": "equals", "value": 100}},
    )

    assert set(found) == {"sess-1", "node-1", "evt-1"}


@pytest.mark.parametrize("size", [0, -1, 1001])
async def test_search_rejects_out_of_range_size_with_422(size):
    async with _client(InMemoryFakeRepository(_tree_events())) as client:
        response = await client.post(SEARCH_PATH, json={"size": size})

    assert response.status_code == 422


async def test_search_results_leave_out_the_events_retention_days():
    stored_event = SessionAuditEvent(
        id="evt-tiered", parent_id="", session_id=100, kind="event",
        status="completed", event_time=NOW, org_id=ORG_ID, retention_days=90,
    )

    async with _client(InMemoryFakeRepository([stored_event])) as client:
        response = await client.post(SEARCH_PATH, json={})

    assert response.status_code == 200
    [item] = response.json()["items"]
    assert item["id"] == "evt-tiered"
    assert "retention_days" not in item
