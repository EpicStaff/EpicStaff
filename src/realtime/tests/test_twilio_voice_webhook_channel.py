import re
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qs

import pytest

from tests.conftest import seal
from utils.twilio_signature import _compute_signature


pytestmark = pytest.mark.usefixtures("app_transport_cryptographer")

CHANNEL_TOKEN = "chan-tok-1"
AUTH_TOKEN = "test-auth-token-1234567890"


def _fake_request(
    auth_token: str | None = AUTH_TOKEN,
    url_path: str = f"/voice/{CHANNEL_TOKEN}",
    form_data: dict | None = None,
    base_url: str = "https://testserver",
) -> SimpleNamespace:
    """Minimal stand-in for `starlette.Request`.

    When `auth_token` is truthy, a valid `X-Twilio-Signature` header is
    computed for the request `_twilio_voice_webhook` will reconstruct
    (`{base_url}{url_path}` with no query, form params from `form_data`), so
    signature validation passes. `base_url` must match whatever
    `twilio_voice_webhook_channel` actually resolves for the given channel
    fixture (the scheme and host of its voice_url) — signature validation binds
    to that resolved public address, not to the caller-supplied request host, so
    callers must pass it explicitly.
    Pass `auth_token=None` to exercise the "no auth_token configured"
    (fail-closed 503) path.
    """
    form_data = form_data or {}
    headers: dict[str, str] = {"host": "testserver"}
    if auth_token:
        full_url = f"{base_url}{url_path}"
        headers["X-Twilio-Signature"] = _compute_signature(
            full_url, form_data, auth_token
        )

    async def form():
        return form_data

    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers=headers,
        url=SimpleNamespace(path=url_path, query=""),
        form=form,
    )


def _twilio_channel(voice_url: str | None):
    """Mimics the `twilio` part of Django's channel lookup: `voice_url` is the channel's own
    public voice address, or None when no public base URL is configured."""
    return {
        "realtime_agent_definition": 42,
        "twilio": {"auth_token": seal(AUTH_TOKEN), "voice_url": voice_url},
    }


OTHER_CHANNEL_TOKEN = "another-orgs-channel"
PUBLIC_HOST = "staff.example.com"
VOICE_URL = f"https://{PUBLIC_HOST}/voice/{CHANNEL_TOKEN}"


@pytest.fixture
def isolated_stream_token_repository(request, monkeypatch):
    """An empty token store holding at most 1 pending token per channel (override with
    `@pytest.mark.parametrize("isolated_stream_token_repository", [n], indirect=True)`), wired
    into `api.main`. The previously registered singleton is restored afterwards."""
    from infrastructure.persistence.stream_token_repository import StreamTokenRepository
    from utils.singleton_meta import SingletonMeta

    monkeypatch.delitem(SingletonMeta._instances, StreamTokenRepository, raising=False)
    repository = StreamTokenRepository(max_tokens_per_key=getattr(request, "param", 1))
    # Recorded after the delitem, so teardown unregisters this instance before the
    # delitem's undo puts back whatever was registered before.
    monkeypatch.setitem(SingletonMeta._instances, StreamTokenRepository, repository)
    monkeypatch.setattr("api.main.stream_token_repository", repository)
    return repository


async def _signed_call_stream_token() -> str:
    from api.main import twilio_voice_webhook_channel

    response = await twilio_voice_webhook_channel(
        CHANNEL_TOKEN, request=_fake_request(base_url=f"https://{PUBLIC_HOST}")
    )
    (parameter,) = ET.fromstring(response.body).find("./Connect/Stream").findall("Parameter")
    return parameter.get("value")


@pytest.fixture
def resolve_channel(monkeypatch):
    """Django's channel lookup is external; each test sets the channel it returns."""

    def _set(channel):
        async def resolve(channel_token):
            return channel.get("realtime_agent_definition"), channel

        monkeypatch.setattr("api.main._resolve_channel_agent", resolve)

    return _set


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("voice_url", "signed_base_url", "stream_host"),
    [
        ("https://calls.example.com/voice/tok", "https://calls.example.com", "calls.example.com"),
        ("https://calls.example.com:8443/voice/tok", "https://calls.example.com:8443", "calls.example.com:8443"),
    ],
    ids=["default-port", "explicit-port"],
)
async def test_signed_call_is_sent_to_the_channels_media_stream(
    resolve_channel, voice_url, signed_base_url, stream_host
):
    """A 200 proves the signature was checked against the channel's public address."""
    from api.main import twilio_voice_webhook_channel

    resolve_channel(_twilio_channel(voice_url=voice_url))

    response = await twilio_voice_webhook_channel(CHANNEL_TOKEN, request=_fake_request(base_url=signed_base_url))

    assert response.status_code == 200
    stream_url = urlparse(ET.fromstring(response.body).find("./Connect/Stream").get("url"))
    assert (stream_url.scheme, stream_url.netloc, stream_url.path) == ("wss", stream_host, f"/voice/{CHANNEL_TOKEN}/stream")


@pytest.mark.asyncio
async def test_the_signature_uses_the_voice_url_host_and_the_requests_own_path(resolve_channel):
    """A number still pointed at an older VoiceUrl reaches the route under another token;
    only the host comes from the channel's voice_url, the path is the one Twilio called."""
    from api.main import twilio_voice_webhook_channel

    resolve_channel(_twilio_channel(voice_url="https://calls.example.com/voice/canonical-token"))
    old_path = "/voice/token-from-an-old-voice-url"

    response = await twilio_voice_webhook_channel(
        CHANNEL_TOKEN,
        request=_fake_request(url_path=old_path, base_url="https://calls.example.com"),
    )

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_twilio_form_post_is_parsed_and_answered_with_twiml(resolve_channel):
    """Twilio posts its call parameters form-encoded; the real request parser must
    read them, or no signature can be validated and every call fails."""
    from httpx import ASGITransport, AsyncClient

    from api.main import app

    base_url = f"https://{PUBLIC_HOST}"
    path = f"/voice/{CHANNEL_TOKEN}"
    call_parameters = {"CallSid": "CA123", "From": "+15550001111", "To": "+10000000000"}
    resolve_channel(_twilio_channel(voice_url=VOICE_URL))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post(
            path,
            data=call_parameters,
            headers={"X-Twilio-Signature": _compute_signature(f"{base_url}{path}", call_parameters, AUTH_TOKEN)},
        )

    assert response.status_code == 200
    assert ET.fromstring(response.content).find("./Connect/Stream") is not None


@pytest.mark.asyncio
async def test_twiml_carries_one_single_use_stream_token_bound_to_the_channel(resolve_channel):
    """Twilio drops the URL query on the Media Stream leg and relays only the nested
    <Parameter>, so the token travels in both, and they must be the same token."""
    from api.main import stream_token_repository, twilio_voice_webhook_channel

    resolve_channel(_twilio_channel(voice_url=VOICE_URL))

    response = await twilio_voice_webhook_channel(
        CHANNEL_TOKEN, request=_fake_request(base_url=f"https://{PUBLIC_HOST}")
    )

    # Parsing fails on any unescaped XML-special character in the URL or token.
    stream = ET.fromstring(response.body).find("./Connect/Stream")
    query_token = parse_qs(urlparse(stream.get("url")).query)["stream_token"][0]
    (parameter,) = stream.findall("Parameter")
    assert (parameter.get("name"), parameter.get("value")) == ("stream_token", query_token)
    assert re.search(r"&(?!amp;)", response.body.decode()) is None
    assert stream_token_repository.consume(query_token, bound_key=CHANNEL_TOKEN) is True
    assert stream_token_repository.consume(query_token, bound_key=CHANNEL_TOKEN) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("isolated_stream_token_repository", [2], indirect=True)
async def test_signed_calls_filling_a_channels_quota_never_drop_another_channels_call(
    resolve_channel, isolated_stream_token_repository
):
    """Every tenant holds its own channel's auth token and can sign any number of
    calls to its own route; that must only ever cost its own pending calls."""
    pending_token_of_another_channel = isolated_stream_token_repository.mint(bound_key=OTHER_CHANNEL_TOKEN)
    resolve_channel(_twilio_channel(voice_url=VOICE_URL))

    oldest, middle, newest = [await _signed_call_stream_token() for _ in range(3)]

    assert isolated_stream_token_repository.consume(pending_token_of_another_channel, bound_key=OTHER_CHANNEL_TOKEN) is True
    # One token per call: with a quota of 2, only the first call's token is gone.
    assert isolated_stream_token_repository.consume(oldest, bound_key=CHANNEL_TOKEN) is False
    assert isolated_stream_token_repository.consume(middle, bound_key=CHANNEL_TOKEN) is True
    assert isolated_stream_token_repository.consume(newest, bound_key=CHANNEL_TOKEN) is True


def _channel_without_auth_token():
    channel = _twilio_channel(voice_url=VOICE_URL)
    channel["twilio"]["auth_token"] = None
    return channel


def _channel_with_undecryptable_auth_token():
    channel = _twilio_channel(voice_url=VOICE_URL)
    channel["twilio"]["auth_token"] = AUTH_TOKEN
    return channel


def _channel_without_agent_definition():
    channel = _twilio_channel(voice_url=VOICE_URL)
    channel["realtime_agent_definition"] = None
    return channel


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("channel", "request_kwargs", "status", "detail"),
    [
        # Not signed by Twilio with this channel's auth token.
        (
            lambda: _twilio_channel(voice_url=VOICE_URL),
            {"auth_token": "someone-elses-token", "base_url": f"https://{PUBLIC_HOST}"},
            403, "Invalid Twilio signature",
        ),
        # A missing auth token must fail closed, never skip signature validation.
        (_channel_without_auth_token, {"auth_token": None}, 503, "Twilio auth not configured"),
        # An auth token the transport key cannot open fails closed the same way.
        (
            _channel_with_undecryptable_auth_token,
            {"base_url": f"https://{PUBLIC_HOST}"},
            503, "Twilio auth not configured",
        ),
        # A correctly signed call to a channel with no agent has nowhere to go.
        # The detail is free text for humans (None = status only).
        (_channel_without_agent_definition, {"base_url": f"https://{PUBLIC_HOST}"}, 404, None),
    ],
    ids=["bad-signature", "no-auth-token", "undecryptable-auth-token", "no-agent-definition"],
)
async def test_call_is_refused_without_twiml(
    resolve_channel, isolated_stream_token_repository, channel, request_kwargs, status, detail
):
    """A refused call mints nothing: the channel's quota is 1 and already used by a
    pending call, so any mint would evict that call's token."""
    from fastapi import HTTPException

    from api.main import twilio_voice_webhook_channel

    pending_token = isolated_stream_token_repository.mint(bound_key=CHANNEL_TOKEN)
    resolve_channel(channel())

    with pytest.raises(HTTPException) as refused:
        await twilio_voice_webhook_channel(CHANNEL_TOKEN, request=_fake_request(**request_kwargs))

    assert refused.value.status_code == status
    if detail is not None:
        assert refused.value.detail == detail
    assert isolated_stream_token_repository.consume(pending_token, bound_key=CHANNEL_TOKEN) is True


@pytest.mark.asyncio
async def test_a_channel_without_a_voice_url_is_refused(resolve_channel, isolated_stream_token_repository):
    """No public base URL is configured: there is no address to validate the signature
    against, so the call fails closed and mints nothing."""
    from fastapi import HTTPException

    from api.main import twilio_voice_webhook_channel

    pending_token = isolated_stream_token_repository.mint(bound_key=CHANNEL_TOKEN)
    resolve_channel(_twilio_channel(voice_url=None))

    with pytest.raises(HTTPException) as refused:
        await twilio_voice_webhook_channel(CHANNEL_TOKEN, request=_fake_request())

    assert (refused.value.status_code, refused.value.detail) == (
        503,
        "No public address configured for this channel.",
    )
    assert isolated_stream_token_repository.consume(pending_token, bound_key=CHANNEL_TOKEN) is True


@pytest.mark.asyncio
async def test_an_undecryptable_auth_token_is_logged_by_field_name_only(resolve_channel, captured_log_messages):
    from api.main import twilio_voice_webhook_channel
    from fastapi import HTTPException

    resolve_channel(_channel_with_undecryptable_auth_token())

    with pytest.raises(HTTPException):
        await twilio_voice_webhook_channel(
            CHANNEL_TOKEN, request=_fake_request(base_url=f"https://{PUBLIC_HOST}")
        )

    logs = "\n".join(captured_log_messages)
    assert "twilio.auth_token could not be decrypted" in logs
    assert AUTH_TOKEN not in logs
