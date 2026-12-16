"""A private market's read token: sent with every request to the market and nowhere else, stored
encrypted, never answered by the API or written to a log; a refused or lost token fails as
`market_access_denied` until a Superadmin replaces it."""

import logging

import httpx
import pytest
from loguru import logger as loguru_logger
from plugins.models import MarketListing, MarketMedia, MarketSource
from tables.services.secrets import secret_encryption

from tests.plugins_tests.market_helpers import (  # noqa: F401
    MARKET_URL,
    MarketServer,
    market,
    market_key,
    media_store,
    png_image,
    run_sync,
    sync_entries,
    sync_stream,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
PREVIEW_URL = f"{SOURCES_URL}preview/"
INSTALL_URL = "/api/admin/plugin-store/install/"
TOKEN = "s3cr3t-Read-Token_0123456789abcdef"
OTHER_TOKEN = "an0ther-Read-Token_fedcba9876543210"
# Every file a sync reads, as the private host sees the requests.
SYNC_FILES = [
    "market.json",
    "market.json.minisig",
    "index.json",
    "index.json.minisig",
    "revocations.json",
    "revocations.json.minisig",
]


@pytest.fixture
def private_server(market, monkeypatch) -> MarketServer:
    """`market`, marked private and served at `MARKET_URL` by a host that answers 401 to any
    request without `Authorization: Bearer <TOKEN>`."""
    market.republish("market", lambda document: document.update(access="token"))
    server = MarketServer(market, read_token=TOKEN)
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)
    return server


def _add(client, market_key, token=TOKEN):
    body = {"url": MARKET_URL, "public_key": market_key.public_key.to_text()}
    if token is not None:
        body["read_token"] = token
    return client.post(SOURCES_URL, body, format="json")


@pytest.fixture
def private_source(superadmin_client, private_server, market_key):
    response = _add(superadmin_client, market_key)
    assert response.status_code == 201, response.content
    return response.json()["id"]


def _sync(client, source_id):
    run_sync(source_id)
    return client.get(f"{SOURCES_URL}{source_id}/").json()


def _authorizations(server, names=None):
    return [
        request.headers.get("authorization")
        for request in server.requests
        if names is None or str(request.url).removeprefix(server.base_url) in names
    ]


# ---- stored encrypted, never answered ----


def test_adding_a_private_market_stores_its_token_encrypted_with_only_the_last_four_shown(
    superadmin_client, private_server, market_key
):
    response = _add(superadmin_client, market_key)

    assert response.status_code == 201
    source = response.json()
    assert source["access"] == "token"
    assert source["read_token"]["configured"] is True
    assert source["read_token"]["tail"] == TOKEN[-4:]
    assert source["read_token"]["set_at"]
    stored = MarketSource.objects.get()
    assert stored.read_token_encrypted != TOKEN and TOKEN not in stored.read_token_encrypted
    assert secret_encryption.decrypt(encryptedtext=stored.read_token_encrypted) == TOKEN
    assert stored.read_token_tail == TOKEN[-4:]


def test_no_response_ever_holds_the_token_or_its_ciphertext(superadmin_client, private_server, market, market_key):
    preview = superadmin_client.post(PREVIEW_URL, {"url": MARKET_URL, "read_token": TOKEN}, format="json")
    created = _add(superadmin_client, market_key)
    source_id = created.json()["id"]
    ciphertext = MarketSource.objects.get().read_token_encrypted
    listed = superadmin_client.get(SOURCES_URL)
    detail = superadmin_client.get(f"{SOURCES_URL}{source_id}/")
    replaced = superadmin_client.put(f"{SOURCES_URL}{source_id}/read-token/", {"read_token": OTHER_TOKEN}, format="json")
    new_ciphertext = MarketSource.objects.get().read_token_encrypted
    removed = superadmin_client.delete(f"{SOURCES_URL}{source_id}/read-token/")

    responses = [preview, created, listed, detail, replaced, removed]
    assert [response.status_code for response in responses] == [200, 201, 200, 200, 200, 200]
    for response in responses:
        content = response.content.decode()
        for secret in (TOKEN, OTHER_TOKEN, ciphertext, new_ciphertext):
            assert secret not in content


# ---- every request carries it ----


def test_preview_add_and_every_file_of_a_sync_carry_the_token(superadmin_client, private_server, market, market_key):
    market.publish("weather", "0.1.0")
    preview = superadmin_client.post(PREVIEW_URL, {"url": MARKET_URL, "read_token": TOKEN}, format="json")
    source_id = _add(superadmin_client, market_key).json()["id"]
    requests_before_sync = len(private_server.requests)

    source = _sync(superadmin_client, source_id)

    assert preview.status_code == 200 and preview.json()["access"] == "token"
    assert source["sync"]["status"] == "ok"
    assert MarketListing.objects.get().plugin_identifier == "weather"
    sync_requests = private_server.requests[requests_before_sync:]
    assert [str(request.url).removeprefix(MARKET_URL) for request in sync_requests] == SYNC_FILES
    assert set(_authorizations(private_server)) == {f"Bearer {TOKEN}"}


def test_a_package_download_carries_the_token(superadmin_client, private_server, private_source, market):
    market.publish("weather", "0.1.0")
    assert _sync(superadmin_client, private_source)["sync"]["status"] == "ok"

    response = superadmin_client.post(
        INSTALL_URL, {"source_id": private_source, "plugin_identifier": "weather", "version": "0.1.0"}, format="json"
    )

    assert response.status_code == 201, response.content
    assert _authorizations(private_server, ["packages/weather/0.1.0.esplugin"]) == [f"Bearer {TOKEN}"]


def test_a_public_source_sends_no_token(superadmin_client, market, market_key, monkeypatch):
    server = MarketServer(market)
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)
    market.publish("weather", "0.1.0")
    source_id = _add(superadmin_client, market_key, token=None).json()["id"]

    _sync(superadmin_client, source_id)

    assert set(_authorizations(server)) == {None}


@pytest.mark.parametrize(
    "open_paths", [(), ("packages/weather/media/",)], ids=["host gates images", "host leaves images open"]
)
def test_a_private_market_s_images_are_stored_and_served_without_login(
    superadmin_client, anonymous_client, market, market_key, media_store, monkeypatch, open_paths
):
    market.republish("market", lambda document: document.update(access="token"))
    server = MarketServer(market, read_token=TOKEN, open_paths=open_paths)
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)
    market.publish("weather", "0.1.0")
    icon = png_image("weather-icon")
    market.set_listing("weather", icon=icon)
    source_id = _add(superadmin_client, market_key).json()["id"]

    _sync(superadmin_client, source_id)

    sha256 = market.image_reference("weather")["sha256"]
    assert MarketMedia.objects.filter(sha256=sha256).exists()
    image_requests = [request for request in server.requests if "/media/" in str(request.url)]
    assert [request.headers.get("authorization") for request in image_requests] == [f"Bearer {TOKEN}"]
    served = anonymous_client.get(f"/api/plugin-store/media/{sha256}/")
    assert served.status_code == 200
    assert served.content == icon


# ---- access denied ----


def test_a_private_market_previewed_without_a_token_asks_for_one(superadmin_client, private_server):
    response = superadmin_client.post(PREVIEW_URL, {"url": MARKET_URL}, format="json")

    assert response.status_code == 502
    [error] = response.json()["errors"]
    assert (error["code"], error["detail"]) == ("market_access_denied", f"{MARKET_URL}market.json answered HTTP 401: this market is private and needs a read token.")


def test_adding_a_private_market_with_a_wrong_token_saves_nothing(superadmin_client, private_server, market_key):
    response = _add(superadmin_client, market_key, token=OTHER_TOKEN)

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_access_denied"
    assert response.json()["errors"][0]["detail"] == (
        f"{MARKET_URL}market.json answered HTTP 401: the market refused EpicStaff's read token; replace it."
    )
    assert not MarketSource.objects.exists()


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_token_fails_the_sync_and_keeps_the_listing(
    superadmin_client, private_server, private_source, market, status
):
    market.publish("weather", "0.1.0")
    good = _sync(superadmin_client, private_source)
    if status == 401:
        private_server.read_token = OTHER_TOKEN
    else:
        private_server.answers["market.json"] = httpx.Response(403)

    failed = _sync(superadmin_client, private_source)

    assert failed["sync"]["status"] == "failing"
    assert failed["sync"]["error_code"] == "market_access_denied"
    assert failed["sync"]["error_message"] == (
        f"{MARKET_URL}market.json answered HTTP {status}: the market refused EpicStaff's read token; replace it."
    )
    assert failed["sync"]["index_sequence"] == good["sync"]["index_sequence"]
    assert MarketListing.objects.get().plugin_identifier == "weather"


def test_a_token_that_can_no_longer_be_decrypted_fails_as_access_denied_without_a_request(
    superadmin_client, private_server, private_source
):
    MarketSource.objects.filter(pk=private_source).update(read_token_encrypted="gAAAAA-not-a-fernet-token")
    requests_before = len(private_server.requests)

    failed = _sync(superadmin_client, private_source)

    assert failed["sync"]["error_code"] == "market_access_denied"
    assert failed["sync"]["error_message"] == (
        "EpicStaff can no longer decrypt this source's read token (the secrets key changed); enter it again."
    )
    assert len(private_server.requests) == requests_before


def test_an_install_with_a_token_that_can_no_longer_be_decrypted_is_access_denied(
    superadmin_client, private_server, private_source, market
):
    market.publish("weather", "0.1.0")
    _sync(superadmin_client, private_source)
    MarketSource.objects.filter(pk=private_source).update(read_token_encrypted="gAAAAA-not-a-fernet-token")

    response = superadmin_client.post(
        INSTALL_URL, {"source_id": private_source, "plugin_identifier": "weather", "version": "0.1.0"}, format="json"
    )

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_access_denied"


# ---- replacing and removing it ----


def test_replacing_a_refused_token_queues_a_sync_that_restores_the_source(
    superadmin_client, superadmin_user, private_server, private_source, market, sync_stream,
    django_capture_on_commit_callbacks,
):
    market.publish("weather", "0.1.0")
    private_server.read_token = OTHER_TOKEN
    assert _sync(superadmin_client, private_source)["sync"]["error_code"] == "market_access_denied"

    with django_capture_on_commit_callbacks(execute=True):
        response = superadmin_client.put(
            f"{SOURCES_URL}{private_source}/read-token/", {"read_token": OTHER_TOKEN}, format="json"
        )

    assert response.status_code == 200
    body = response.json()
    assert body["read_token"]["configured"] is True and body["read_token"]["tail"] == OTHER_TOKEN[-4:]
    assert body["sync"]["activity"] == "queued"
    assert sync_entries(sync_stream) == [{"source_id": str(private_source), "requested_by": str(superadmin_user.id)}]
    assert _sync(superadmin_client, private_source)["sync"]["status"] == "ok"


def test_removing_the_token_queues_a_sync_the_private_market_refuses(
    superadmin_client, private_server, private_source, sync_stream, django_capture_on_commit_callbacks
):
    MarketSource.objects.filter(pk=private_source).update(sync_queued_at=None)

    with django_capture_on_commit_callbacks(execute=True):
        response = superadmin_client.delete(f"{SOURCES_URL}{private_source}/read-token/")

    assert response.status_code == 200
    assert response.json()["read_token"] == {"configured": False, "tail": None, "set_at": None}
    assert response.json()["sync"]["activity"] == "queued"
    assert len(sync_entries(sync_stream)) == 1
    assert MarketSource.objects.values_list("read_token_encrypted", flat=True).get() is None
    failed = _sync(superadmin_client, private_source)
    assert failed["sync"]["error_message"] == (
        f"{MARKET_URL}market.json answered HTTP 401: this market is private and needs a read token."
    )


def test_removing_a_token_a_source_does_not_have_answers_200(superadmin_client, market, market_key, monkeypatch):
    server = MarketServer(market)
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)
    source_id = _add(superadmin_client, market_key, token=None).json()["id"]

    response = superadmin_client.delete(f"{SOURCES_URL}{source_id}/read-token/")

    assert response.status_code == 200
    assert response.json()["read_token"]["configured"] is False


def test_a_token_set_on_a_public_source_is_sent_from_then_on(superadmin_client, market, market_key, monkeypatch):
    server = MarketServer(market)
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)
    source_id = _add(superadmin_client, market_key, token=None).json()["id"]
    superadmin_client.put(f"{SOURCES_URL}{source_id}/read-token/", {"read_token": TOKEN}, format="json")
    server.requests.clear()

    _sync(superadmin_client, source_id)

    assert set(_authorizations(server)) == {f"Bearer {TOKEN}"}


# ---- never logged ----


@pytest.fixture
def every_log_line():
    """Every loguru and stdlib record written during the test, httpx and httpcore at DEBUG."""
    lines = []
    sink_id = loguru_logger.add(lambda message: lines.append(str(message)), level="DEBUG")

    class Collect(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    handler = Collect(level=logging.DEBUG)
    loggers = [logging.getLogger(name) for name in ("", "httpx", "httpcore")]
    levels = [each.level for each in loggers]
    for each in loggers:
        each.addHandler(handler)
        each.setLevel(logging.DEBUG)
    yield lines
    for each, level in zip(loggers, levels):
        each.removeHandler(handler)
        each.setLevel(level)
    loguru_logger.remove(sink_id)


def test_the_token_never_reaches_a_log_line(
    superadmin_client, private_server, market, market_key, every_log_line, log_messages
):
    market.publish("weather", "0.1.0")
    superadmin_client.post(PREVIEW_URL, {"url": MARKET_URL, "read_token": TOKEN}, format="json")
    source_id = _add(superadmin_client, market_key).json()["id"]
    ciphertext = MarketSource.objects.get().read_token_encrypted
    _sync(superadmin_client, source_id)
    superadmin_client.post(
        INSTALL_URL, {"source_id": source_id, "plugin_identifier": "weather", "version": "0.1.0"}, format="json"
    )
    private_server.read_token = OTHER_TOKEN
    _sync(superadmin_client, source_id)
    superadmin_client.put(f"{SOURCES_URL}{source_id}/read-token/", {"read_token": OTHER_TOKEN}, format="json")
    superadmin_client.delete(f"{SOURCES_URL}{source_id}/read-token/")

    assert any("HTTP Request: GET" in line for line in every_log_line), "httpx's request log was not captured"
    for line in every_log_line:
        for secret in (TOKEN, OTHER_TOKEN, ciphertext):
            assert secret not in line, line
    assert any(line.startswith("plugins.market.source_previewed") and "read_token=true" in line for line in log_messages)
    assert any(line.startswith("plugins.market.source_added") and "read_token=true" in line for line in log_messages)
    changes = [line.rsplit("change=", 1)[1] for line in log_messages if "plugins.market.read_token_changed" in line]
    assert changes == ["replaced", "removed"]
