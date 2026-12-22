"""An organization id reused after a delete never reads the deleted organization's events.

The audit token carries the organization's creation time; every read - search, the
duration filter's and match-scope expansion's follow-up queries, value lists and
exports - leaves out events older than it. Runs over HTTP against the in-memory
repository, with the organization id the same for both organizations' events.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from fakeredis import FakeAsyncRedis
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.controllers.domain_router import build_domain_router
from app.core import settings
from app.domains.sessions.domain import SESSIONS
from app.domains.user_actions.domain import USER_ACTIONS
from app.main import register_exception_handlers
from app.services.export_job_service import ExportJobService
from src.shared.models import SessionAuditEvent, UserActionEvent
from tests._auth import auth
from tests._fakes import InMemoryFakeRepository

pytestmark = pytest.mark.asyncio

ORG_ID = 7
# 2026-01-01T12:00:00.500000Z, the reused organization's creation time.
ORG_CREATED = datetime(2026, 1, 1, 12, 0, 0, 500000, tzinfo=timezone.utc)
ORG_CREATED_AT = 1767268800.5
SEARCH_PATH = "/api/audit/sessions/search"
EXPORT_PATH = "/api/audit/sessions/export"


def _session_event(event_id, kind, event_time, *, parent_id="", **fields) -> SessionAuditEvent:
    return SessionAuditEvent(
        id=event_id, session_id=100, kind=kind, parent_id=parent_id,
        event_time=event_time, org_id=ORG_ID, **fields,
    )


# The live organization's session: a session doc created at the very moment the
# organization was, one node, and the node's Start and Finish 3 seconds apart.
CURRENT_EVENTS = [
    _session_event("sess-1", "session", ORG_CREATED),
    _session_event("node-1", "node", ORG_CREATED + timedelta(seconds=1), parent_id="sess-1"),
    _session_event(
        "evt-start", "event", ORG_CREATED + timedelta(seconds=2), parent_id="node-1",
        details={"message_type": "start"},
    ),
    _session_event(
        "evt-finish", "event", ORG_CREATED + timedelta(seconds=5), parent_id="node-1",
        status="failed", details={"message_type": "finish"},
    ),
]
CURRENT_IDS = {"sess-1", "node-1", "evt-start", "evt-finish"}

# The deleted organization's rows under the same org, session and parent ids. Each one
# would change the answer if a follow-up query read it: an earlier Start makes node-1
# a day long, and a Session End gives the still-running sess-1 a status.
DELETED_ORG_EVENTS = [
    _session_event(
        "deleted-start", "event", ORG_CREATED - timedelta(days=1), parent_id="node-1",
        details={"message_type": "start"},
    ),
    _session_event(
        "deleted-session-end", "event", ORG_CREATED - timedelta(microseconds=1),
        parent_id="sess-1", status="completed", details={"message_type": "session_end"},
    ),
]


def _app(repositories: dict) -> FastAPI:
    app = FastAPI()
    app.include_router(build_domain_router(SESSIONS))
    app.include_router(build_domain_router(USER_ACTIONS))
    register_exception_handlers(app)
    app.state.repositories = repositories
    return app


def _client(app: FastAPI, **claims) -> AsyncClient:
    headers = auth(**{"org_id": ORG_ID, "org_created_at": ORG_CREATED_AT, **claims})
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=headers)


async def _search(events, body: dict, **claims) -> list[dict]:
    app = _app({SESSIONS.name: InMemoryFakeRepository(events)})
    async with _client(app, **claims) as client:
        response = await client.post(SEARCH_PATH, json=body)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def test_search_returns_events_from_the_organizations_creation_on():
    items = await _search(CURRENT_EVENTS + DELETED_ORG_EVENTS, {})

    assert {item["id"] for item in items} == CURRENT_IDS
    # Its only Session End is the deleted organization's, so the session is still running.
    assert {item["id"]: item["status"] for item in items}["sess-1"] is None


@pytest.mark.parametrize(
    ("match_scope", "matched_id", "expected_ids"),
    [
        ({"children": True}, "node-1", {"node-1", "evt-start", "evt-finish"}),
        ({"children": True}, "sess-1", CURRENT_IDS),
        ({"full_session_history": True}, "evt-finish", CURRENT_IDS),
        ({"rows_before": 10}, "evt-finish", CURRENT_IDS),
    ],
    ids=["children-of-node", "children-of-session", "full-session-history", "rows-before"],
)
async def test_match_scope_expansion_never_pulls_in_older_events(
    match_scope, matched_id, expected_ids
):
    items = await _search(
        CURRENT_EVENTS + DELETED_ORG_EVENTS,
        {"filters": {"field": "id", "op": "equals", "value": matched_id}, "match_scope": match_scope},
    )

    assert {item["id"] for item in items} == expected_ids


async def test_duration_filter_measures_only_events_from_the_organizations_creation_on():
    items = await _search(
        CURRENT_EVENTS + DELETED_ORG_EVENTS,
        {
            "filters": {
                "op": "and",
                "children": [
                    {"field": "kind", "op": "equals", "value": "node"},
                    {"field": "duration", "op": "lte", "value": 10},
                ],
            }
        },
    )

    assert [item["id"] for item in items] == ["node-1"]


@pytest.mark.parametrize(
    ("created_days_ago", "retention_days", "expected_ids"),
    [
        # 0 still means no retention window: everything since the creation is read.
        (100, 0, {"age-40d", "age-20d", "age-1d"}),
        (100, 30, {"age-20d", "age-1d"}),
        # Inside the retention window but older than the organization.
        (10, 30, {"age-1d"}),
        (10, 0, {"age-1d"}),
    ],
)
async def test_retention_window_and_creation_time_both_bound_the_search(
    created_days_ago, retention_days, expected_ids
):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    events = [
        _session_event(f"age-{days}d", "event", now - timedelta(days=days))
        for days in (101, 40, 20, 1)
    ]
    org_created_at = (now - timedelta(days=created_days_ago)).timestamp()

    items = await _search(
        events, {}, org_created_at=org_created_at, retention_days=retention_days
    )

    assert {item["id"] for item in items} == expected_ids


async def test_value_list_leaves_out_values_only_recorded_before_the_organization():
    def user_action(event_id, target_type, event_time):
        return UserActionEvent(
            id=event_id, org_id=ORG_ID, event_time=event_time, actor_user_id=1,
            actor_email="user@example.com", action="created", target_type=target_type,
        )

    events = [
        user_action("ua-deleted-org", "storage", ORG_CREATED - timedelta(microseconds=1)),
        user_action("ua-at-creation", "flow", ORG_CREATED),
        user_action("ua-later", "agent", ORG_CREATED + timedelta(days=1)),
    ]
    app = _app({USER_ACTIONS.name: InMemoryFakeRepository(events)})

    async with _client(app, AUDIT=None, USER_AUDIT=["read"]) as client:
        response = await client.get("/api/audit/user_actions/values/target_type")

    assert response.status_code == 200
    assert response.json()["values"] == ["agent", "flow"]


async def test_export_file_holds_only_events_from_the_organizations_creation_on(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "AUDITOR_EXPORT_DATA_DIR", str(tmp_path))
    app = _app({SESSIONS.name: InMemoryFakeRepository(CURRENT_EVENTS + DELETED_ORG_EVENTS)})
    redis_client = FakeAsyncRedis(decode_responses=True)
    app.state.export_job_service = ExportJobService(redis_client)

    async with _client(app) as client:
        started = await client.post(
            EXPORT_PATH,
            json={"format": "json", "match_scope": {"full_session_history": True}},
        )
        download = await client.get(
            f"{EXPORT_PATH}/{started.json()['job_id']}"
        )
    await redis_client.aclose()

    assert download.status_code == 200
    assert {row["id"] for row in json.loads(download.content)} == CURRENT_IDS
