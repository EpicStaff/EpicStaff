"""Who may call the audit routes, checked over HTTP against the real app with real tokens.

No lifespan runs, so no OpenSearch or Redis is needed: every request here is meant to
stop at the authorization gate, except the one accepted token, which reads an in-memory
repository.
"""

import math
import time
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import app.main as auditor_main
from app.domains.registry import enabled_domains
from app.domains.user_actions.domain import USER_ACTIONS
from app.main import create_app
from src.shared.models import UserActionEvent
from tests._auth import DEFAULT_CLAIMS, auth
from tests._fakes import InMemoryFakeRepository

pytestmark = pytest.mark.asyncio

SEARCH = ("POST", "/api/audit/sessions/search")
VALUES = ("GET", "/api/audit/user_actions/values/target_type")
EXPORT_ENDPOINTS = [
    ("POST", "/api/audit/sessions/export"),
    ("GET", "/api/audit/sessions/export"),
    ("GET", "/api/audit/sessions/export/some-job"),
    ("DELETE", "/api/audit/sessions/export/some-job"),
]


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


async def _call(client, endpoint, headers):
    method, path = endpoint
    return await client.request(method, path, headers=headers, json={})


@pytest.mark.parametrize(
    "headers",
    [
        {},
        auth(iss="someone-else"),
        auth(iss=None),
        auth(exp=None),
        auth(retention_days=None),
    ],
    ids=["no-token", "wrong-issuer", "missing-issuer", "missing-expiry", "missing-retention"],
)
async def test_invalid_token_is_rejected_with_401(client, headers):
    response = await _call(client, SEARCH, headers)

    assert response.status_code == 401


ISSUED_AT = int(time.time())


@pytest.mark.parametrize("endpoint", [SEARCH, VALUES, *EXPORT_ENDPOINTS])
@pytest.mark.parametrize(
    "org_created_at",
    [None, str(ISSUED_AT - 60), True, -1.0, math.nan, math.inf, ISSUED_AT + 1],
    ids=["missing", "string", "bool", "negative", "nan", "infinite", "later-than-issue-time"],
)
async def test_token_without_a_usable_organization_creation_time_is_rejected_with_401(
    client, endpoint, org_created_at
):
    """Every read is bounded below by it, so a token that cannot bound one reads nothing."""
    headers = auth(
        iat=ISSUED_AT, org_created_at=org_created_at, AUDIT=["read", "export"], USER_AUDIT=["read"]
    )

    response = await _call(client, endpoint, headers)

    assert response.status_code == 401


async def test_creation_time_within_the_issue_second_is_accepted(monkeypatch):
    """`iat` is whole seconds; an organization created in the same second as the token
    has a creation time a fraction later than it."""
    issued_at = int(time.time()) - 3600
    monkeypatch.setattr(
        auditor_main,
        "DOMAINS",
        enabled_domains(sessions_enabled=False, user_actions_enabled=True),
    )
    app = auditor_main.create_app()
    event = UserActionEvent(
        id="ua-1", org_id=DEFAULT_CLAIMS["org_id"], event_time=datetime.now(timezone.utc),
        actor_user_id=1, actor_email="user@example.com", action="created", target_type="flow",
    )
    app.state.repositories = {USER_ACTIONS.name: InMemoryFakeRepository([event])}
    headers = auth(iat=issued_at, org_created_at=issued_at + 0.9, AUDIT=None, USER_AUDIT=["read"])

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await _call(client, VALUES, headers)

    assert response.status_code == 200
    assert response.json()["values"] == ["flow"]


@pytest.mark.parametrize(
    ("endpoint", "headers"),
    [
        (SEARCH, auth(AUDIT=None, BILLING=["read"])),
        (SEARCH, auth(AUDIT=None, actions=["read"])),
        (SEARCH, auth(AUDIT="read")),
        *[(endpoint, auth(AUDIT=["read"])) for endpoint in EXPORT_ENDPOINTS],
        (EXPORT_ENDPOINTS[0], auth(AUDIT=None, BILLING=["export"])),
    ],
    ids=[
        "search-grant-on-another-resource",
        "search-legacy-flat-actions-claim",
        "search-malformed-resource-claim",
        "start-export-with-read-only",
        "list-exports-with-read-only",
        "download-export-with-read-only",
        "delete-export-with-read-only",
        "export-grant-on-another-resource",
    ],
)
async def test_token_without_the_routes_grant_is_rejected_with_403(client, endpoint, headers):
    response = await _call(client, endpoint, headers)

    assert response.status_code == 403
