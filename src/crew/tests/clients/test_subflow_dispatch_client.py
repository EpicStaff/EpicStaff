import json
from datetime import datetime

import httpx
import pytest
from clients import subflow_dispatch as subflow_dispatch_module
from clients.subflow_dispatch import (
    COULD_NOT_START_MESSAGE,
    RETRY_BACKOFF_SECONDS,
    DispatchOutcome,
    SubflowDispatchClient,
)

BASE_URL = "http://django:8000/api/"
COULD_NOT_START = DispatchOutcome(False, None, COULD_NOT_START_MESSAGE)


async def _started(handler, api_key="secret") -> SubflowDispatchClient:
    client = SubflowDispatchClient(
        BASE_URL, api_key=api_key, timeout=5.0, transport=httpx.MockTransport(handler)
    )
    await client.start()
    return client


@pytest.fixture
def waits(monkeypatch):
    """Record retry waits instead of sleeping."""
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(subflow_dispatch_module.asyncio, "sleep", fake_sleep)
    return recorded


@pytest.mark.asyncio
async def test_dispatch_posts_to_internal_route():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(
            method=request.method,
            path=request.url.path,
            host=request.headers["Host"],
            api_key=request.headers["X-API-Key"],
            body=json.loads(request.content),
        )
        return httpx.Response(201, json={"started": True, "session_id": 42, "error": None})

    client = await _started(handler)
    await client.dispatch(7, 3, {"a": 1})
    await client.close()

    assert seen == {
        "method": "POST",
        "path": "/api/internal/sessions/7/subflow-dispatch/",
        "host": "localhost",
        "api_key": "secret",
        "body": {"node_id": 3, "input": {"a": 1}},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body"),
    [
        (201, {"started": True, "session_id": 42, "error": None}),
        (400, {"started": False, "session_id": 42, "error": "subflow is not valid"}),
        (404, {"started": False, "session_id": None, "error": "subflow not found"}),
        (409, {"started": False, "session_id": None, "error": "dispatch limit reached"}),
        (503, {"started": False, "session_id": None, "error": "subflow run was refused"}),
    ],
)
async def test_dispatch_returns_the_dispatch_body_whatever_the_status(status, body):
    client = await _started(lambda request: httpx.Response(status, json=body))

    assert await client.dispatch(7, 3, {}) == DispatchOutcome(**body)
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, json={"detail": "Internal server error"}),
        httpx.Response(401, json={"detail": "Invalid API key"}),
        httpx.Response(502, text="<html>Bad Gateway</html>"),
        httpx.Response(201, text="not json"),
        httpx.Response(201, json=["started"]),
        httpx.Response(201, json={"started": True, "session_id": 42}),
        httpx.Response(201, json={"started": "yes", "session_id": 42, "error": None}),
        httpx.Response(201, json={"started": True, "session_id": True, "error": None}),
        httpx.Response(409, json={"started": False, "session_id": None, "error": 5}),
    ],
    ids=[
        "500-detail",
        "401-detail",
        "html",
        "not-json",
        "json-list",
        "missing-key",
        "started-not-bool",
        "session-id-bool",
        "error-not-string",
    ],
)
async def test_response_without_the_dispatch_body_is_a_failure(response):
    client = await _started(lambda request: response)

    assert await client.dispatch(7, 3, {}) == COULD_NOT_START
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(
            503,
            json={
                "status_code": 503,
                "code": "server_busy",
                "message": "The server is busy. Please retry shortly.",
            },
        ),
        httpx.Response(503, text="<html>Service Unavailable</html>"),
        httpx.Response(503),
    ],
    ids=["request-admission", "html", "empty"],
)
async def test_503_without_the_dispatch_body_is_server_busy(response):
    client = await _started(lambda request: response)

    assert await client.dispatch(7, 3, {}) == DispatchOutcome(
        False, None, "server is busy; subflow not started"
    )
    await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        httpx.ReadTimeout("slow"),
        httpx.WriteError("broken pipe"),
        httpx.RemoteProtocolError("server disconnected"),
    ],
    ids=["read-timeout", "write-error", "remote-protocol-error"],
)
async def test_error_after_the_request_may_have_been_sent_is_not_retried(waits, error):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        raise error

    client = await _started(handler)
    outcome = await client.dispatch(7, 3, {})
    await client.close()

    assert calls == 1
    assert waits == []
    assert outcome == DispatchOutcome(
        False, None, "subflow start was interrupted; it may still have started"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.ConnectTimeout("slow"), httpx.PoolTimeout("slow")])
async def test_timeout_before_the_request_was_sent_is_a_plain_failure(waits, error):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        raise error

    client = await _started(handler)

    assert await client.dispatch(7, 3, {}) == COULD_NOT_START
    await client.close()
    assert calls == 1
    assert waits == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unserializable",
    [float("nan"), datetime(2026, 1, 1)],
    ids=["nan", "datetime"],
)
async def test_input_that_is_not_json_fails_without_sending_or_raising(unserializable):
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(201, json={"started": True, "session_id": 1, "error": None})

    client = await _started(handler)

    assert await client.dispatch(7, 3, {"value": unserializable}) == COULD_NOT_START
    await client.close()
    assert sent == []


@pytest.mark.asyncio
async def test_connection_error_is_retried(waits):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise httpx.ConnectError("refused")
        return httpx.Response(201, json={"started": True, "session_id": 9, "error": None})

    client = await _started(handler)
    outcome = await client.dispatch(7, 3, {})
    await client.close()

    assert outcome == DispatchOutcome(True, 9, None)
    assert calls == 3
    assert waits == list(RETRY_BACKOFF_SECONDS[:2])


@pytest.mark.asyncio
async def test_connection_failing_on_every_attempt_is_a_failure_after_all_retries(waits):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("refused")

    client = await _started(handler)
    outcome = await client.dispatch(7, 3, {})
    await client.close()

    assert outcome == COULD_NOT_START
    assert calls == len(RETRY_BACKOFF_SECONDS) + 1
    assert waits == list(RETRY_BACKOFF_SECONDS)


@pytest.mark.asyncio
async def test_missing_api_key_fails_without_sending():
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(201, json={"started": True, "session_id": 1, "error": None})

    client = await _started(handler, api_key=None)

    assert await client.dispatch(7, 3, {}) == COULD_NOT_START
    await client.close()
    assert sent == []


@pytest.mark.asyncio
async def test_dispatch_before_start_fails_without_raising():
    client = SubflowDispatchClient(BASE_URL, api_key="secret", timeout=5.0)

    assert await client.dispatch(7, 3, {}) == COULD_NOT_START
