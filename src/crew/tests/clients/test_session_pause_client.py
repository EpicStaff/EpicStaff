import httpx
import pytest
from clients import session_pause as session_pause_module
from clients.session_pause import PauseOutcome, SessionPauseClient
from src.shared.models import PauseRequest

BASE_URL = "http://django:8000/api/"

PAUSE_REQUEST = PauseRequest(
    interrupt_id="interrupt-1",
    node_id=31,
    message="Approve the refund of order 7?",
    checkpoint="Y2hlY2twb2ludA==",
    checkpoint_format="langgraph-jsonplus/1",
    langgraph_version="1.2.11",
    envelope={"tokens_used": 0, "remembered_outputs": []},
)


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    async def fake_sleep(seconds):
        return None

    monkeypatch.setattr(session_pause_module.asyncio, "sleep", fake_sleep)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first_error",
    [
        pytest.param(httpx.ReadTimeout("read timed out"), id="read-timeout"),
        pytest.param(httpx.ReadError("connection reset"), id="read-error"),
    ],
)
async def test_a_pause_whose_answer_was_lost_is_sent_again_and_stored(first_error):
    # Django may have stored the first call; it keys a pause on interrupt_id, so a resend is safe.
    sent: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        if len(sent) == 1:
            raise first_error
        return httpx.Response(201, json={})

    client = SessionPauseClient(
        BASE_URL, api_key="secret", timeout=5.0, transport=httpx.MockTransport(handler)
    )
    await client.start()
    outcome = await client.pause(77, PAUSE_REQUEST)
    await client.close()

    assert outcome == PauseOutcome.STORED
    assert len(sent) == 2
    assert sent[0] == sent[1]
