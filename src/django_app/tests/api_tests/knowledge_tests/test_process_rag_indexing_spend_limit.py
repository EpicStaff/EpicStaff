"""POST /api/process-rag-indexing/ refuses to start indexing while the collection's organisation
is at its spend limit, and otherwise tells knowledge_new which organisation pays for it."""

from datetime import UTC, datetime
from unittest.mock import patch

import fakeredis
import httpx
import pytest
from django.urls import reverse
from rest_framework import status

from tables.clients.knowledge import KnowledgeClient
from tables.services.redis_service import RedisService

pytestmark = pytest.mark.django_db

YEARLY_LIMIT = "100.00"
KNOWLEDGE_SERVICE = httpx.URL(KnowledgeClient.HOST)


@pytest.fixture
def spend_redis():
    redis = fakeredis.FakeRedis(server=fakeredis.FakeServer())
    with patch.object(RedisService(), "_redis_client", redis):
        yield redis


def _year_spent(redis, org, spent: str) -> None:
    # The ledger reads the current period from the clock, so the year is taken from it too.
    redis.hset(f"org:{org.id}:spend:limits", mapping={"year": YEARLY_LIMIT})
    redis.set(f"org:{org.id}:spend:year:{datetime.now(UTC).year}", spent)


@pytest.fixture
def knowledge_requests(monkeypatch):
    """Requests sent to knowledge_new, each answered 202 as when indexing starts."""
    sent = []

    def fake_request(client, method, url, **kwargs):
        target = client.base_url.join(url)
        assert (target.host, target.port) == (KNOWLEDGE_SERVICE.host, KNOWLEDGE_SERVICE.port)
        sent.append((method, target.path, kwargs.get("json")))
        return httpx.Response(202, request=httpx.Request(method, target))

    monkeypatch.setattr(httpx.Client, "request", fake_request)
    return sent


def _start_indexing(client, config):
    return client.post(
        reverse("process-rag-indexing"),
        {"rag_id": config.naive_rag_id, "rag_type": "naive", "document_config_ids": [config.pk]},
        format="json",
    )


def test_indexing_is_refused_with_429_and_never_reaches_knowledge_at_the_limit(
    auth_client, naive_rag_document_config, default_org, spend_redis, knowledge_requests
):
    _year_spent(spend_redis, default_org, "150")

    response = _start_indexing(auth_client, naive_rag_document_config)

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS, response.content
    body = response.json()
    next_year = datetime.now(UTC).year + 1
    assert body["type"] == "client_error"
    [refusal] = body["errors"]
    assert (refusal["code"], refusal["attr"], refusal["context"]) == (
        "spend_limit_reached",
        None,
        {
            "period": "year",
            "limit_usd": YEARLY_LIMIT,
            "spent_usd": "150.000000",
            "resets_at": f"{next_year}-01-01T00:00:00Z",
        },
    )
    assert refusal["detail"]
    assert knowledge_requests == []


def test_indexing_under_the_limit_is_sent_to_knowledge_with_the_organisation(
    auth_client, naive_rag_document_config, default_org, spend_redis, knowledge_requests
):
    _year_spent(spend_redis, default_org, "99.99")

    response = _start_indexing(auth_client, naive_rag_document_config)

    assert response.status_code == status.HTTP_202_ACCEPTED, response.content
    index_requests = [body for method, path, body in knowledge_requests if path.endswith("/index/")]
    assert len(index_requests) == 1
    assert index_requests[0]["org_id"] == default_org.id
