"""Every market source decision is logged with the acting SuperAdmin, the URL and the key's fingerprint."""

import json

import httpx
import pytest
from loguru import logger as loguru_logger
from utils.logger import truncate_filter

from tests.plugins_tests.market_helpers import (  # noqa: F401
    MARKET_URL,
    MarketServer,
    market,
    market_key,
    market_server,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
# utils.logger cuts a message at 200 characters; every line must fit with realistic values.
MAX_MESSAGE_LENGTH = 200


def _lines(messages, prefix):
    return [message for message in messages if message.startswith(prefix)]


def _actor(user):
    return f"actor={user.email} (id {user.pk})"


def _add(client, market_key):
    response = client.post(
        SOURCES_URL, {"url": MARKET_URL, "public_key": market_key.public_key.to_text()}, format="json"
    )
    assert response.status_code == 201
    return response.json()["id"]


def test_a_preview_names_the_superadmin_the_key_and_the_url(
    superadmin_client, superadmin_user, market_server, market_key, log_messages
):
    superadmin_client.post(f"{SOURCES_URL}preview/", {"url": MARKET_URL}, format="json")

    key = market_key.public_key
    assert _lines(log_messages, "plugins.market.source_previewed") == [
        f"plugins.market.source_previewed {_actor(superadmin_user)} key_id={key.display_id}",
        f"plugins.market.source_previewed key_id={key.display_id} fingerprint={key.fingerprint}",
        f"plugins.market.source_previewed key_id={key.display_id} url={MARKET_URL}",
    ]


def test_adding_names_the_superadmin_the_source_its_pinned_key_and_its_url(
    superadmin_client, superadmin_user, market_server, market_key, log_messages
):
    source_id = _add(superadmin_client, market_key)

    key = market_key.public_key
    lines = _lines(log_messages, "plugins.market.source_added")
    assert lines == [
        f"plugins.market.source_added {_actor(superadmin_user)} source={source_id} name='Example market'",
        f"plugins.market.source_added source={source_id} key_id={key.display_id} fingerprint={key.fingerprint}",
        f"plugins.market.source_added source={source_id} url={MARKET_URL}",
    ]
    assert all(len(line) <= MAX_MESSAGE_LENGTH for line in lines)


def test_removing_names_the_superadmin_the_source_its_keys_and_its_url(
    superadmin_client, superadmin_user, market_server, market_key, log_messages
):
    source_id = _add(superadmin_client, market_key)

    superadmin_client.delete(f"{SOURCES_URL}{source_id}/")

    key = market_key.public_key
    assert _lines(log_messages, "plugins.market.source_removed") == [
        f"plugins.market.source_removed {_actor(superadmin_user)} source={source_id} name='Example market'",
        f"plugins.market.source_removed source={source_id} key_id={key.display_id} fingerprint={key.fingerprint}",
        f"plugins.market.source_removed source={source_id} url={MARKET_URL}",
    ]


def test_a_sync_logs_its_outcome_and_a_refused_one_as_a_warning(
    superadmin_client, superadmin_user, market_server, market_key, log_messages
):
    source_id = _add(superadmin_client, market_key)
    superadmin_client.post(f"{SOURCES_URL}{source_id}/sync/")
    market_server.answers["index.json"] = httpx.Response(503)

    superadmin_client.post(f"{SOURCES_URL}{source_id}/sync/")

    assert _lines(log_messages, "plugins.market.synced") == [
        f"plugins.market.synced {_actor(superadmin_user)} source={source_id} index_sequence=1 listings=0 "
        "skipped_entry_count=0"
    ]
    assert _lines(log_messages, "plugins.market.sync_failed") == [
        f"plugins.market.sync_failed {_actor(superadmin_user)} source={source_id} code=market_unreachable",
        f"plugins.market.sync_failed source={source_id} message={MARKET_URL}index.json answered HTTP 503 instead of 200.",
    ]


def test_a_sync_logs_the_total_of_skipped_index_entries_not_only_the_detailed_ones(
    superadmin_client, superadmin_user, market_server, market, market_key, log_messages
):
    source_id = _add(superadmin_client, market_key)
    market.publish("weather", "0.1.0")

    def add_sixty_plugins_for_a_newer_hook_api(index):
        [weather] = index["plugins"]
        version = {**weather["versions"][0], "platform": {**weather["versions"][0]["platform"], "hook_api": 2}}
        index["plugins"] += [{**weather, "id": f"newer-{number:02d}", "versions": [version]} for number in range(60)]

    market.republish_unreadable_index(add_sixty_plugins_for_a_newer_hook_api)

    superadmin_client.post(f"{SOURCES_URL}{source_id}/sync/")

    sequence = json.loads(market.read("index.json"))["sequence"]
    lines = _lines(log_messages, "plugins.market.synced")
    assert lines == [
        f"plugins.market.synced {_actor(superadmin_user)} source={source_id} index_sequence={sequence} "
        "listings=1 skipped_entry_count=60"
    ]
    assert all(len(line) <= MAX_MESSAGE_LENGTH for line in lines)


def test_no_market_file_content_is_logged(superadmin_client, market_server, market, market_key, log_messages):
    source_id = _add(superadmin_client, market_key)
    market.publish("weather", "0.1.0")

    superadmin_client.post(f"{SOURCES_URL}{source_id}/sync/")

    assert not [message for message in log_messages if "Forecasts for the places" in message or "signing_keys" in message]


@pytest.fixture
def log_records():
    """`{message, extra}` of every log record written during the test, as a sink's filter sees it."""
    records = []
    sink_id = loguru_logger.add(
        lambda message: records.append({"message": message.record["message"], "extra": dict(message.record["extra"])}),
        level="INFO",
    )
    yield records
    loguru_logger.remove(sink_id)


def test_a_long_url_reaches_the_log_whole(superadmin_client, market, market_key, monkeypatch, log_records):
    long_url = "https://market.example/" + "/".join(["a-long-path-segment"] * 40) + "/"
    server = MarketServer(market, base_url=long_url)
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)

    response = superadmin_client.post(
        SOURCES_URL, {"url": long_url, "public_key": market_key.public_key.to_text()}, format="json"
    )

    assert response.status_code == 201
    [url_line] = [record for record in log_records if record["message"].startswith("plugins.market.source_added source=") and " url=" in record["message"]]
    assert url_line["message"].endswith(f"url={long_url}")
    assert len(url_line["message"]) > MAX_MESSAGE_LENGTH
    as_the_console_sees_it = dict(url_line)
    truncate_filter(as_the_console_sees_it)
    assert as_the_console_sees_it["message"] == url_line["message"]


def test_a_sync_that_brings_a_new_market_name_logs_the_old_and_the_new(
    superadmin_client, market_server, market, market_key, log_messages
):
    source_id = _add(superadmin_client, market_key)

    def rename(document):
        document["name"] = "Renamed market"

    market.republish("market", rename)
    market.republish("index", lambda index: index.update(market="Renamed market"))
    market.republish("revocations", lambda revocations: revocations.update(market="Renamed market"))
    superadmin_client.post(f"{SOURCES_URL}{source_id}/sync/")

    assert _lines(log_messages, "plugins.market.renamed") == [
        f"plugins.market.renamed source={source_id} from='Example market' to='Renamed market'"
    ]
