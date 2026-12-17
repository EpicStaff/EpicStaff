"""Every market source decision is logged with the acting SuperAdmin, the URL and the key's fingerprint."""

import copy
import json

import httpx
import pytest
from loguru import logger as loguru_logger
from utils.logger import truncate_filter

from plugins.models import PluginRevocationNotice

from tests.plugins_tests.market_helpers import (  # noqa: F401
    MARKET_URL,
    REVOCATION_REASON,
    MarketServer,
    install_and_approve,
    market,
    market_key,
    market_server,
    revoke_and_sync,
    run_sync,
    smtp_relay,
    superadmins,
)
from tests.plugins_tests.package_builder import SETTINGS_PERMISSIONS, sample_manifest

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
        f"plugins.market.source_previewed {_actor(superadmin_user)} key_id={key.display_id} read_token=false "
        "internal_network=false ca_certificates=0",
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
        f"plugins.market.source_added {_actor(superadmin_user)} source={source_id} name='Example market' "
        "read_token=false",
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
        f"plugins.market.source_removed {_actor(superadmin_user)} source={source_id} name='Example market' "
        "bound_plugins=0",
        f"plugins.market.source_removed source={source_id} key_id={key.display_id} fingerprint={key.fingerprint}",
        f"plugins.market.source_removed source={source_id} url={MARKET_URL}",
    ]


def test_a_sync_logs_its_outcome_and_a_refused_one_as_a_warning(
    superadmin_client, superadmin_user, market_server, market_key, log_messages
):
    source_id = _add(superadmin_client, market_key)
    run_sync(source_id)
    market_server.answers["index.json"] = httpx.Response(503)

    run_sync(source_id, requested_by=superadmin_user.pk)

    # The background job syncs as the system; who asked is on the sync_requested line.
    assert _lines(log_messages, "plugins.market.synced") == [
        f"plugins.market.synced actor=system (id None) source={source_id} trigger=scheduled index_sequence=1 "
        "listings=0 skipped_entry_count=0"
    ]
    assert _lines(log_messages, "plugins.market.sync_failed") == [
        f"plugins.market.sync_failed actor=system (id None) source={source_id} trigger=requested "
        "code=market_unreachable",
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

    run_sync(source_id)

    sequence = json.loads(market.read("index.json"))["sequence"]
    lines = _lines(log_messages, "plugins.market.synced")
    assert lines == [
        f"plugins.market.synced actor=system (id None) source={source_id} trigger=scheduled "
        f"index_sequence={sequence} listings=1 skipped_entry_count=60"
    ]
    assert all(len(line) <= MAX_MESSAGE_LENGTH for line in lines)


def test_no_market_file_content_is_logged(superadmin_client, market_server, market, market_key, log_messages):
    source_id = _add(superadmin_client, market_key)
    market.publish("weather", "0.1.0")

    run_sync(source_id)

    assert not [message for message in log_messages if "Forecasts for the places" in message or "signing_keys" in message]


@pytest.fixture
def log_records():
    """`{message, extra, level}` of every log record written during the test, as a sink's filter sees it."""
    records = []
    sink_id = loguru_logger.add(
        lambda message: records.append(
            {
                "message": message.record["message"],
                "extra": dict(message.record["extra"]),
                "level": message.record["level"].name,
            }
        ),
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
    run_sync(source_id)

    assert _lines(log_messages, "plugins.market.renamed") == [
        f"plugins.market.renamed source={source_id} from='Example market' to='Renamed market'"
    ]


@pytest.mark.parametrize(
    ("include", "previous", "logged"),
    [(True, False, "include_beta=true was=false"), (False, True, "include_beta=false was=true"),
     (False, False, "include_beta=false was=false")],
)
def test_a_beta_opt_in_names_the_superadmin_the_source_and_the_previous_setting(
    superadmin_client, superadmin_user, market_server, market_key, log_messages, include, previous, logged
):
    source_id = _add(superadmin_client, market_key)
    superadmin_client.patch(f"{SOURCES_URL}{source_id}/", {"include_beta": previous}, format="json")
    log_messages.clear()

    superadmin_client.patch(f"{SOURCES_URL}{source_id}/", {"include_beta": include}, format="json")

    assert _lines(log_messages, "plugins.market.beta_changed") == [
        f"plugins.market.beta_changed {_actor(superadmin_user)} source={source_id} {logged}"
    ]


def test_sync_now_names_the_superadmin_and_whether_it_queued_a_sync(
    superadmin_client, superadmin_user, market_server, market_key, log_messages
):
    source_id = _add(superadmin_client, market_key)

    superadmin_client.post(f"{SOURCES_URL}{source_id}/sync/")

    # Adding queued the first sync, so the click found it queued.
    assert _lines(log_messages, "plugins.market.sync_requested") == [
        f"plugins.market.sync_requested {_actor(superadmin_user)} source={source_id} queued=true",
        f"plugins.market.sync_requested {_actor(superadmin_user)} source={source_id} queued=false",
    ]


# ---- installs from the Store ----

INSTALL_URL = "/api/admin/plugin-store/install/"
PACKAGES_URL = "/api/admin/plugins/packages/"


@pytest.fixture
def weather_listed(superadmin_client, market_server, market, market_key):
    source_id = _add(superadmin_client, market_key)
    market.publish("weather", "0.1.0")
    run_sync(source_id)
    assert superadmin_client.get(f"{SOURCES_URL}{source_id}/").json()["sync"]["status"] == "ok"
    return source_id


def _install(client, source_id, version="0.1.0"):
    return client.post(
        INSTALL_URL, {"source_id": source_id, "plugin_identifier": "weather", "version": version}, format="json"
    )


@pytest.mark.usefixtures("package_store", "spa_root")
def test_an_install_names_the_superadmin_the_source_the_index_and_the_package_then_its_sha256_and_url(
    superadmin_client, superadmin_user, weather_listed, market, log_messages
):
    review = _install(superadmin_client, weather_listed).json()

    sequence = json.loads(market.read("index.json"))["sequence"]
    lines = _lines(log_messages, "plugins.market.installed")
    assert lines == [
        f"plugins.market.installed {_actor(superadmin_user)} source={weather_listed} plugin=weather version=0.1.0 "
        f"upgrade_from=none package={review['id']} index_sequence={sequence} trigger=manual",
        f"plugins.market.installed package={review['id']} sha256={review['sha256']}",
        f"plugins.market.installed package={review['id']} url={MARKET_URL}packages/weather/0.1.0.esplugin",
    ]
    assert all(len(line) <= MAX_MESSAGE_LENGTH for line in lines[:2])
    [upload_line] = _lines(log_messages, "PluginInstallationService.upload actor=")
    assert upload_line.endswith(f"trust=trusted signer=Example market market_source={weather_listed}")


@pytest.mark.usefixtures("package_store", "spa_root")
def test_a_refused_install_is_a_warning_with_its_code_and_its_message_on_an_audit_line(
    superadmin_client, superadmin_user, weather_listed, log_records
):
    _install(superadmin_client, weather_listed, version="9.9.9")

    refused = [record for record in log_records if record["message"].startswith("plugins.market.install_refused")]
    assert [(record["level"], record["extra"].get("audit", False), record["message"]) for record in refused] == [
        (
            "WARNING",
            False,
            f"plugins.market.install_refused {_actor(superadmin_user)} source={weather_listed} plugin='weather' "
            "version='9.9.9' code=market_listing_changed",
        ),
        (
            "WARNING",
            True,
            f"plugins.market.install_refused source={weather_listed} plugin='weather' code=market_listing_changed "
            "message=9.9.9 is not a stable version of weather in the market's listing any more. Load the Store again.",
        ),
    ]


@pytest.mark.usefixtures("package_store", "spa_root")
def test_approving_a_market_package_names_its_source_and_removing_the_source_counts_its_plugins(
    superadmin_client, superadmin_user, weather_listed, log_messages, django_capture_on_commit_callbacks
):
    review = _install(superadmin_client, weather_listed).json()
    with django_capture_on_commit_callbacks(execute=True):
        superadmin_client.post(f"{PACKAGES_URL}{review['id']}/approve/", {}, format="json")

    superadmin_client.delete(f"{SOURCES_URL}{weather_listed}/")

    [approve_line] = _lines(log_messages, "PluginInstallationService.approve actor=")
    assert approve_line.endswith(f"untrusted_acknowledged=False market_source={weather_listed}")
    [removed_line] = _lines(log_messages, f"plugins.market.source_removed {_actor(superadmin_user)}")
    assert removed_line.endswith("bound_plugins=1")


@pytest.mark.usefixtures("package_store", "spa_root")
def test_an_update_names_the_version_it_upgrades_and_a_refused_one_its_code(
    superadmin_client, superadmin_user, weather_listed, market, log_messages, django_capture_on_commit_callbacks
):
    review = _install(superadmin_client, weather_listed).json()
    with django_capture_on_commit_callbacks(execute=True):
        superadmin_client.post(f"{PACKAGES_URL}{review['id']}/approve/", {}, format="json")
    market.publish("weather", "0.2.0")
    run_sync(weather_listed)
    assert superadmin_client.get(f"{SOURCES_URL}{weather_listed}/").json()["sync"]["status"] == "ok"

    update = _install(superadmin_client, weather_listed, version="0.2.0").json()
    _install(superadmin_client, weather_listed, version="0.1.0")

    sequence = json.loads(market.read("index.json"))["sequence"]
    installed = _lines(log_messages, f"plugins.market.installed {_actor(superadmin_user)}")
    assert installed[-1] == (
        f"plugins.market.installed {_actor(superadmin_user)} source={weather_listed} plugin=weather version=0.2.0 "
        f"upgrade_from=0.1.0 package={update['id']} index_sequence={sequence} trigger=manual"
    )
    assert len(installed[-1]) <= MAX_MESSAGE_LENGTH
    assert _lines(log_messages, "plugins.market.install_refused") == [
        f"plugins.market.install_refused {_actor(superadmin_user)} source={weather_listed} plugin='weather' "
        "version='0.1.0' code=plugin_version_not_newer",
        f"plugins.market.install_refused source={weather_listed} plugin='weather' code=plugin_version_not_newer "
        "message=0.1.0 is not newer than the installed 0.1.0",
    ]


# ---- revocations and automatic updates ----


@pytest.mark.usefixtures("package_store", "spa_root")
def test_a_revocation_is_logged_when_found_emailed_and_withdrawn_without_its_reason_or_an_address(
    superadmin_client, weather_listed, market, smtp_relay, superadmins, log_messages, django_capture_on_commit_callbacks
):
    install_and_approve(superadmin_client, weather_listed, "0.1.0", django_capture_on_commit_callbacks)
    log_messages.clear()

    revoke_and_sync(market, weather_listed, "weather", ["0.1.0"])
    market.republish("revocations", lambda document: document["revocations"].clear())
    run_sync(weather_listed)

    notice = PluginRevocationNotice.objects.get()
    lines = [
        *_lines(log_messages, "plugins.market.revocation_found"),
        *_lines(log_messages, "plugins.market.revocation_alert"),
        *_lines(log_messages, "plugins.market.revocation_withdrawn"),
    ]
    assert lines == [
        f"plugins.market.revocation_found source={weather_listed} plugin=weather version=0.1.0 notice={notice.pk}",
        f"plugins.market.revocation_alert source={weather_listed} notices=1 recipients=2 sent=true",
        f"plugins.market.revocation_withdrawn source={weather_listed} plugin=weather version=0.1.0",
    ]
    everything = "\n".join(log_messages)
    assert REVOCATION_REASON not in everything
    assert not [address for address in superadmins if address in everything]


@pytest.mark.usefixtures("package_store", "spa_root")
def test_a_held_automatic_update_is_logged_as_the_system_with_its_reasons(
    superadmin_client, weather_listed, market, log_messages, django_capture_on_commit_callbacks
):
    install_and_approve(superadmin_client, weather_listed, "0.1.0", django_capture_on_commit_callbacks)
    superadmin_client.patch(f"{SOURCES_URL}{weather_listed}/", {"update_policy": "automatic"}, format="json")
    market.publish(manifest=sample_manifest(version="0.1.1", user_permissions=copy.deepcopy(SETTINGS_PERMISSIONS)))
    log_messages.clear()

    with django_capture_on_commit_callbacks(execute=True):
        run_sync(weather_listed)

    [held] = _lines(log_messages, "plugins.market.automatic_update")
    assert held == (
        f"plugins.market.automatic_update actor=system (id None) source={weather_listed} plugin=weather "
        "version=0.1.1 outcome=held reasons=user_permissions automatic=true"
    )
    assert len(held) <= MAX_MESSAGE_LENGTH
    [rejected] = _lines(log_messages, "PluginInstallationService.reject actor=")
    assert rejected.startswith("PluginInstallationService.reject actor=system (id None) ")
