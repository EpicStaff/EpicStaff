"""SuperAdmin market sources: preview, confirm, list, show, sync now, remove, and the gate on every
route."""

import json
from datetime import timedelta

import httpx
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from epicstaff_plugin.cli.main import main as plugin_cli
from epicstaff_plugin.signing import SecretKey, generate_secret_key, sign
from django.utils import timezone
from epicstaff_plugin.market_signing import index_trusted_comment, market_trusted_comment
from plugins.exceptions import MarketError
from plugins.models import MarketFailureCode, MarketListing, MarketSource, MarketSourceKey, Plugin
from rest_framework.test import APIClient

from tests.error_envelope import attr_details, error_codes
from tests.plugins_tests.conftest import reload_root_urlconf
from tests.plugins_tests.market_check_fakes import RefusingMarketCheck
from tests.plugins_tests.market_helpers import (  # noqa: F401
    MARKET_NAME,
    MARKET_URL,
    MarketFolder,
    MarketServer,
    market,
    market_key,
    market_server,
    revoke,
    run_sync,
    sync_entries,
    sync_stream,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
PREVIEW_URL = f"{SOURCES_URL}preview/"
# Browsing is for every signed-in person (test_plugin_store_api); it is mounted only with the
# platform on, like the admin routes.
STORE_URL = "/api/plugin-store/"


def _preview(client, url=MARKET_URL):
    return client.post(PREVIEW_URL, {"url": url}, format="json")


def _add(client, public_key, url=MARKET_URL):
    return client.post(SOURCES_URL, {"url": url, "public_key": public_key}, format="json")


def test_a_preview_shows_the_market_and_the_key_that_signed_it_and_saves_nothing(
    superadmin_client, market_server, market_key
):
    response = _preview(superadmin_client, "https://MARKET.example/epicstaff")

    assert response.status_code == 200
    assert response.json() == {
        "url": MARKET_URL,
        "name": MARKET_NAME,
        "description": "Plugins reviewed by Example.",
        "homepage": "https://example.com/",
        "contact": "market@example.com",
        "access": "public",
        "signing_key": {
            "key_id": market_key.public_key.display_id,
            "public_key": market_key.public_key.to_text(),
            "fingerprint": market_key.public_key.fingerprint,
        },
        "signing_keys": [
            {
                "key_id": market_key.public_key.display_id,
                "public_key": market_key.public_key.to_text(),
                "fingerprint": market_key.public_key.fingerprint,
                "status": "active",
            }
        ],
    }
    assert MarketSource.objects.count() == 0
    assert market_server.requested_names == ["market.json", "market.json.minisig"]


def test_the_preview_fingerprint_is_the_one_the_cli_printed(superadmin_client, tmp_path_factory, capsys, monkeypatch):
    directory = tmp_path_factory.mktemp("cli-market")
    prefix = directory / "market-key"
    assert plugin_cli(["keygen", "--out", str(prefix)]) == 0
    [printed] = [line for line in capsys.readouterr().out.splitlines() if line.startswith("fingerprint: ")]
    cli_key = SecretKey.from_file_text(prefix.with_name("market-key.key").read_text())
    server = MarketServer(MarketFolder(directory / "market", cli_key))
    monkeypatch.setattr("plugins.market.market_fetcher.market_transport", server.transport)

    preview = _preview(superadmin_client).json()

    assert f"fingerprint: {preview['signing_key']['fingerprint']}" == printed


def test_a_market_json_signed_by_a_key_it_does_not_list_is_refused(superadmin_client, market_server, market):
    stranger = generate_secret_key()
    market_server.answers["market.json.minisig"] = _signature_response(
        market.read("market.json"), stranger, "market protocol=1"
    )

    response = _preview(superadmin_client)

    assert response.status_code == 502
    body = response.json()
    assert body["errors"][0]["code"] == "market_signature_invalid"
    assert stranger.public_key.display_id in body["errors"][0]["detail"]


def test_an_invalid_market_json_lists_each_problem(superadmin_client, market_server, market, market_key):
    broken = b'{"protocol": 1, "signing_keys": []}'
    market_server.answers["market.json"] = _response(broken)
    market_server.answers["market.json.minisig"] = _signature_response(broken, market_key, "market protocol=1")

    response = _preview(superadmin_client)

    assert response.status_code == 502
    body = response.json()
    assert set(error_codes(body)) == {"market_invalid"}
    assert {"attr": "market.name", "detail": "Field required"} in attr_details(body)
    assert all(error["attr"].startswith("market.") for error in attr_details(body))


def test_a_refused_address_says_why(superadmin_client, market_server):
    response = _preview(superadmin_client, "http://market.example/epicstaff/")

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "market_url_refused"
    assert response.json()["errors"][0]["detail"] == "The market address must start with https://."
    assert market_server.requests == []


def test_a_market_that_is_not_there_is_unreachable(superadmin_client, market_server):
    response = _preview(superadmin_client, "https://market.example/elsewhere/")

    assert response.status_code == 502
    [error] = response.json()["errors"]
    assert (error["code"], error["detail"]) == ("market_unreachable", "https://market.example/elsewhere/market.json answered HTTP 404 instead of 200.")


def test_confirming_saves_the_source_with_the_previewed_key_pinned(
    superadmin_client, superadmin_user, market_server, market_key
):
    response = _add(superadmin_client, market_key.public_key.to_text(), url="https://market.example/epicstaff")

    assert response.status_code == 201
    source = response.json()
    assert source["url"] == MARKET_URL
    assert (source["name"], source["description"], source["homepage"]) == (
        MARKET_NAME,
        "Plugins reviewed by Example.",
        "https://example.com/",
    )
    [pinned] = source["pinned_keys"]
    assert (pinned["key_id"], pinned["fingerprint"]) == (
        market_key.public_key.display_id,
        market_key.public_key.fingerprint,
    )
    assert pinned["pinned_at"]
    assert source["sync"] == {
        "status": "never_synced",
        "last_attempt_at": None,
        "last_success_at": None,
        "error_code": None,
        "error_message": None,
        "index_sequence": 1,
        "skipped_entry_count": 0,
        "skipped_entries": [],
        "activity": "queued",
        "next_scheduled_at": None,
        "overdue": False,
        "stale": False,
        "index_expires_at": None,
    }
    assert source["listing_count"] == 0
    assert source["created_by"] == {"id": superadmin_user.id, "email": superadmin_user.email}
    stored_key = MarketSourceKey.objects.get()
    assert (stored_key.source_id, stored_key.public_key, stored_key.pinned_by_id) == (
        source["id"],
        market_key.public_key.to_text(),
        superadmin_user.id,
    )


def test_confirming_stores_the_index_and_revocations_sequences_as_the_baseline_and_nothing_else(
    superadmin_client, market_server, market, market_key
):
    market.publish("weather", "0.1.0")
    market.republish("revocations", revoke("weather", ["0.1.0"]))
    index = json.loads(market.read("index.json"))

    source_id = _add(superadmin_client, market_key.public_key.to_text()).json()["id"]

    source = MarketSource.objects.get(pk=source_id)
    assert (source.index_sequence, source.revocations_sequence) == (index["sequence"], index["revocations_sequence"])
    assert (source.index_sequence, source.revocations_sequence) == (3, 2)
    assert (source.sync_status, source.revocations, MarketListing.objects.count()) == ("never_synced", [], 0)
    assert market_server.requested_names[-4:] == [
        "index.json",
        "index.json.minisig",
        "revocations.json",
        "revocations.json.minisig",
    ]


def test_confirming_a_market_serving_revocations_older_than_its_index_names_saves_nothing(
    superadmin_client, market_server, market, market_key
):
    older = market.snapshot("revocations")
    market.republish("revocations", revoke("weather", ["0.1.0"]))
    market.restore(older)

    response = _add(superadmin_client, market_key.public_key.to_text())

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_rolled_back"
    assert response.json()["errors"][0]["detail"].startswith("revocations.json sequence 1 is older than the 2 the index names")
    assert (MarketSource.objects.count(), MarketSourceKey.objects.count()) == (0, 0)


def test_confirming_a_market_whose_index_is_signed_with_another_key_saves_nothing(
    superadmin_client, market_server, market, market_key
):
    market.republish("index", lambda index: None, signed_with=generate_secret_key())

    response = _add(superadmin_client, market_key.public_key.to_text())

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_signature_invalid"
    assert MarketSource.objects.count() == 0


def test_confirming_a_key_that_no_longer_signs_the_market_saves_nothing(
    superadmin_client, market_server, market_key, tmp_path_factory
):
    previewed = _preview(superadmin_client).json()["signing_key"]["public_key"]
    impostor_key = generate_secret_key()
    impostor = MarketFolder(tmp_path_factory.mktemp("impostor") / "market", impostor_key)
    for name in ("market.json", "market.json.minisig"):
        market_server.answers[name] = _response(impostor.read(name))

    response = _add(superadmin_client, previewed)

    assert response.status_code == 409
    body = response.json()
    assert body["errors"][0]["code"] == "market_key_changed"
    assert impostor_key.public_key.fingerprint in body["errors"][0]["detail"]
    assert market_key.public_key.fingerprint in body["errors"][0]["detail"]
    assert (MarketSource.objects.count(), MarketSourceKey.objects.count()) == (0, 0)


def test_an_address_already_added_is_refused_however_it_is_spelled(superadmin_client, market_server, market_key):
    assert _add(superadmin_client, market_key.public_key.to_text()).status_code == 201
    requests_before = len(market_server.requests)

    response = _add(superadmin_client, market_key.public_key.to_text(), url="https://Market.Example/epicstaff")

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "market_source_exists"
    assert response.json()["errors"][0]["detail"] == f"{MARKET_URL} is already a market source."
    assert MarketSource.objects.count() == 1
    assert len(market_server.requests) == requests_before


@pytest.mark.parametrize("public_key", ["", "not a key", "RW" + "!" * 54])
def test_confirming_needs_a_public_key_in_minisign_form(superadmin_client, market_server, public_key):
    response = _add(superadmin_client, public_key)

    assert response.status_code == 400
    assert MarketSource.objects.count() == 0
    assert market_server.requests == []


def test_the_list_and_the_detail_show_the_sources(superadmin_client, market_server, market_key):
    added = _add(superadmin_client, market_key.public_key.to_text()).json()

    listed = superadmin_client.get(SOURCES_URL)
    detail = superadmin_client.get(f"{SOURCES_URL}{added['id']}/")

    assert listed.status_code == 200 and detail.status_code == 200
    assert listed.json() == [added]
    assert detail.json() == added
    assert (added["access"], added["read_token"], added["proposed_keys"]) == (
        "public",
        {"configured": False, "tail": None, "set_at": None},
        [],
    )
    assert added["pinned_keys"][0]["market_status"] == "active"


def test_the_list_and_the_detail_show_what_the_last_sync_skipped(superadmin_client, market_server, market, market_key):
    source_id = _add(superadmin_client, market_key.public_key.to_text()).json()["id"]
    market.publish("weather", "0.1.0")

    def for_a_newer_hook_api(index):
        index["plugins"][0]["versions"][0]["platform"]["hook_api"] = 2

    market.republish_unreadable_index(for_a_newer_hook_api)
    run_sync(source_id)

    [listed] = superadmin_client.get(SOURCES_URL).json()
    detail = superadmin_client.get(f"{SOURCES_URL}{source_id}/").json()

    expected = {
        "skipped_entry_count": 1,
        "skipped_entries": [
            {
                "plugin_id": "weather",
                "version": None,
                "whole_plugin": True,
                "problems": [
                    {"loc": "index.plugins[0].versions[0].platform.hook_api", "message": "Input should be 1"}
                ],
            }
        ],
    }
    for source in (listed, detail):
        assert {name: source["sync"][name] for name in expected} == expected
        assert source["sync"]["status"] == "ok"
        assert source["listing_count"] == 0


@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("get", ""),
        ("delete", ""),
        ("post", "sync/"),
        ("patch", ""),
        ("post", "keys/confirm/"),
        ("put", "read-token/"),
        ("delete", "read-token/"),
    ],
)
def test_an_unknown_source_is_not_found(superadmin_client, method, suffix):
    response = getattr(superadmin_client, method)(
        f"{SOURCES_URL}999999/{suffix}",
        {"update_policy": "automatic", "public_key": generate_secret_key().public_key.to_text(), "read_token": TOKEN},
        format="json",
    )

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "market_source_not_found"


def test_removing_a_source_deletes_its_keys_and_listings(superadmin_client, market_server, market_key):
    source_id = _add(superadmin_client, market_key.public_key.to_text()).json()["id"]
    market_server.folder.publish()
    run_sync(source_id)
    assert MarketListing.objects.count() == 1

    response = superadmin_client.delete(f"{SOURCES_URL}{source_id}/")

    assert response.status_code == 204
    assert response.content == b""
    assert (MarketSource.objects.count(), MarketSourceKey.objects.count(), MarketListing.objects.count()) == (0, 0, 0)


@pytest.mark.usefixtures("package_store", "spa_root")
def test_removing_a_source_leaves_its_installed_plugins_running_and_keeps_their_source_url(
    superadmin_client, market_server, market_key, django_capture_on_commit_callbacks
):
    source_id = _add(superadmin_client, market_key.public_key.to_text()).json()["id"]
    market_server.folder.publish()
    run_sync(source_id)
    review = superadmin_client.post(
        "/api/admin/plugin-store/install/",
        {"source_id": source_id, "plugin_identifier": "weather", "version": "0.1.0"},
        format="json",
    ).json()
    with django_capture_on_commit_callbacks(execute=True):
        superadmin_client.post(f"/api/admin/plugins/packages/{review['id']}/approve/", {}, format="json")
    before = Plugin.objects.values("state", "current_package_id").get()

    assert superadmin_client.delete(f"{SOURCES_URL}{source_id}/").status_code == 204

    plugin = Plugin.objects.get()
    assert {"state": plugin.state, "current_package_id": plugin.current_package_id} == before
    assert (plugin.market_source_id, plugin.market_source_url) == (None, MARKET_URL)
    detail = superadmin_client.get("/api/admin/plugins/weather/").json()
    assert detail["state"] == "running"
    assert detail["market_source"] == {"id": None, "name": None, "url": MARKET_URL}


# ---- sync now ----


def test_adding_a_source_queues_its_first_sync_for_the_worker(
    superadmin_client, superadmin_user, market_server, market_key, sync_stream, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = _add(superadmin_client, market_key.public_key.to_text())

    source_id = response.json()["id"]
    assert response.json()["sync"]["activity"] == "queued"
    assert sync_entries(sync_stream) == [{"source_id": str(source_id), "requested_by": str(superadmin_user.id)}]


def test_sync_now_queues_one_sync_and_answers_202_with_the_source(
    superadmin_client, superadmin_user, existing_source, sync_stream, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = superadmin_client.post(f"{SOURCES_URL}{existing_source}/sync/")

    assert response.status_code == 202
    body = response.json()
    assert body["id"] == existing_source
    assert (body["sync"]["status"], body["sync"]["activity"]) == ("never_synced", "queued")
    assert "next_scheduled_at" in body["sync"]
    assert sync_entries(sync_stream) == [{"source_id": str(existing_source), "requested_by": str(superadmin_user.id)}]
    assert MarketSource.objects.get(pk=existing_source).sync_queued_at is not None


@pytest.mark.parametrize(
    ("column", "activity"), [("sync_queued_at", "queued"), ("sync_started_at", "running")]
)
def test_sync_now_while_a_sync_is_queued_or_running_queues_nothing_more(
    superadmin_client, existing_source, sync_stream, django_capture_on_commit_callbacks, column, activity
):
    moment = timezone.now()
    MarketSource.objects.filter(pk=existing_source).update(**{column: moment})

    with django_capture_on_commit_callbacks(execute=True):
        first = superadmin_client.post(f"{SOURCES_URL}{existing_source}/sync/")
        second = superadmin_client.post(f"{SOURCES_URL}{existing_source}/sync/")

    assert (first.status_code, second.status_code) == (202, 202)
    assert second.json()["sync"]["activity"] == activity
    assert sync_entries(sync_stream) == []
    assert MarketSource.objects.values_list(column, flat=True).get(pk=existing_source) == moment


def test_the_worker_s_sync_shows_on_the_source_once_it_ran(superadmin_client, existing_source, market_server):
    market_server.folder.publish()
    superadmin_client.post(f"{SOURCES_URL}{existing_source}/sync/")

    run_sync(existing_source)

    sync = superadmin_client.get(f"{SOURCES_URL}{existing_source}/").json()["sync"]
    assert (sync["status"], sync["activity"]) == ("ok", "idle")
    assert sync["next_scheduled_at"] is not None and sync["overdue"] is False


def test_a_scheduled_sync_more_than_fifteen_minutes_late_shows_as_overdue(superadmin_client, existing_source):
    MarketSource.objects.filter(pk=existing_source).update(next_sync_at=timezone.now() - timedelta(minutes=16))
    overdue = superadmin_client.get(f"{SOURCES_URL}{existing_source}/").json()["sync"]["overdue"]
    MarketSource.objects.filter(pk=existing_source).update(next_sync_at=timezone.now() - timedelta(minutes=14))
    on_time = superadmin_client.get(f"{SOURCES_URL}{existing_source}/").json()["sync"]["overdue"]

    assert (overdue, on_time) == (True, False)


# ---- what adding checks: the protocol and the limits ----


def _sign_index_with_protocol(market, protocol):
    document = json.loads(market.read("index.json"))
    document["protocol"] = protocol
    document["sequence"] += 1
    raw = json.dumps(document).encode("utf-8")
    market.write("index.json", raw)
    market.write(
        "index.json.minisig",
        sign(raw, market.secret_key, trusted_comment=index_trusted_comment(document["sequence"], raw),
             untrusted_comment="test").encode("ascii"),
    )


def test_adding_a_market_whose_index_uses_another_protocol_says_so_and_saves_nothing(
    superadmin_client, market_server, market, market_key
):
    _sign_index_with_protocol(market, 2)

    response = _add(superadmin_client, market_key.public_key.to_text())

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_protocol_unsupported"
    assert response.json()["errors"][0]["detail"] == (
        "index.json uses market protocol 2; this reader supports protocol 1 only. "
        "Update EpicStaff to read this market."
    )
    assert (MarketSource.objects.count(), MarketSourceKey.objects.count()) == (0, 0)


def test_previewing_a_market_of_another_protocol_says_so(superadmin_client, market_server, market, market_key):
    document = json.loads(market.read("market.json"))
    document["protocol"] = 2
    raw = json.dumps(document).encode("utf-8")
    market_server.answers["market.json"] = _response(raw)
    market_server.answers["market.json.minisig"] = _signature_response(raw, market_key, market_trusted_comment())

    response = _preview(superadmin_client)

    assert response.status_code == 502
    assert response.json()["errors"][0]["code"] == "market_protocol_unsupported"
    assert "uses market protocol 2" in response.json()["errors"][0]["detail"]


def test_adding_a_market_whose_files_go_over_the_check_s_limits_saves_nothing(
    superadmin_client, market_server, market_key, monkeypatch
):
    failure = MarketError(
        MarketFailureCode.OVER_LIMIT,
        "Checking index.json used more than 30 seconds of CPU time, so EpicStaff stopped it.",
    )
    monkeypatch.setattr(
        "plugins.market.market_source_service.IsolatedMarketCheck", lambda: RefusingMarketCheck(failure)
    )

    response = _add(superadmin_client, market_key.public_key.to_text())

    assert response.status_code == 502
    assert (response.json()["errors"][0]["code"], response.json()["errors"][0]["detail"]) == (
        "market_over_limit",
        "Checking index.json used more than 30 seconds of CPU time, so EpicStaff stopped it.",
    )
    assert (MarketSource.objects.count(), MarketSourceKey.objects.count()) == (0, 0)


# ---- the update policy ----


def test_a_new_source_waits_for_review_and_the_policy_shows_on_the_list_and_the_detail(
    superadmin_client, market_server, market_key
):
    added = _add(superadmin_client, market_key.public_key.to_text()).json()

    assert added["update_policy"] == "manual"
    assert superadmin_client.get(SOURCES_URL).json()[0]["update_policy"] == "manual"


@pytest.mark.parametrize("policy", ["automatic", "manual"])
def test_setting_the_update_policy_answers_the_source_and_is_logged(
    superadmin_client, superadmin_user, existing_source, log_messages, policy
):
    MarketSource.objects.filter(pk=existing_source).update(update_policy="automatic" if policy == "manual" else "manual")
    previous = "automatic" if policy == "manual" else "manual"

    response = superadmin_client.patch(f"{SOURCES_URL}{existing_source}/", {"update_policy": policy}, format="json")

    assert response.status_code == 200, response.content
    assert response.json() == superadmin_client.get(f"{SOURCES_URL}{existing_source}/").json()
    assert response.json()["update_policy"] == policy
    assert MarketSource.objects.get(pk=existing_source).update_policy == policy
    assert [line for line in log_messages if line.startswith("plugins.market.update_policy_changed")] == [
        f"plugins.market.update_policy_changed actor={superadmin_user.email} (id {superadmin_user.pk}) "
        f"source={existing_source} policy={policy} was={previous}"
    ]


@pytest.mark.parametrize("body", [{"update_policy": "sometimes"}, {"update_policy": None}, {}, {"name": "Renamed"}])
def test_an_update_policy_that_is_not_one_of_the_two_is_refused(superadmin_client, existing_source, body):
    response = superadmin_client.patch(f"{SOURCES_URL}{existing_source}/", body, format="json")

    assert response.status_code == 400
    source = MarketSource.objects.get(pk=existing_source)
    assert (source.update_policy, source.name) == ("manual", MARKET_NAME)


# ---- the beta opt-in ----


def test_a_new_source_offers_no_beta_versions(superadmin_client, market_server, market_key):
    added = _add(superadmin_client, market_key.public_key.to_text()).json()

    assert added["include_beta"] is False
    assert superadmin_client.get(SOURCES_URL).json()[0]["include_beta"] is False


@pytest.mark.parametrize(
    ("previous", "include", "queued"),
    [(False, True, True), (True, False, False), (True, True, False), (False, False, False)],
    ids=["turned on", "turned off", "already on", "already off"],
)
def test_setting_the_beta_opt_in_answers_the_source_and_queues_a_sync_only_when_turned_on(
    superadmin_client, superadmin_user, existing_source, log_messages, sync_stream,
    django_capture_on_commit_callbacks, previous, include, queued,
):
    MarketSource.objects.filter(pk=existing_source).update(include_beta=previous)

    with django_capture_on_commit_callbacks(execute=True):
        response = superadmin_client.patch(f"{SOURCES_URL}{existing_source}/", {"include_beta": include}, format="json")

    assert response.status_code == 200, response.content
    assert response.json() == superadmin_client.get(f"{SOURCES_URL}{existing_source}/").json()
    assert response.json()["include_beta"] is include
    assert response.json()["sync"]["activity"] == ("queued" if queued else "idle")
    source = MarketSource.objects.get(pk=existing_source)
    assert (source.include_beta, source.update_policy, source.sync_queued_at is not None) == (
        include, "manual", queued
    )
    assert sync_entries(sync_stream) == (
        [{"source_id": str(existing_source), "requested_by": str(superadmin_user.id)}] if queued else []
    )
    assert len([line for line in log_messages if line.startswith("plugins.market.beta_changed")]) == 1


def test_turning_beta_on_while_a_sync_runs_asks_for_one_more(superadmin_client, superadmin_user, existing_source):
    MarketSource.objects.filter(pk=existing_source).update(sync_started_at=timezone.now())

    response = superadmin_client.patch(f"{SOURCES_URL}{existing_source}/", {"include_beta": True}, format="json")

    assert response.status_code == 200, response.content
    source = MarketSource.objects.get(pk=existing_source)
    assert (source.sync_rerun_requested_at is not None, source.sync_rerun_requested_by_id) == (True, superadmin_user.pk)


def test_the_update_policy_and_the_beta_opt_in_are_set_in_one_call(superadmin_client, existing_source):
    response = superadmin_client.patch(
        f"{SOURCES_URL}{existing_source}/", {"update_policy": "automatic", "include_beta": True}, format="json"
    )

    assert response.status_code == 200, response.content
    assert (response.json()["update_policy"], response.json()["include_beta"]) == ("automatic", True)


@pytest.mark.parametrize("body", [{"include_beta": None}, {"include_beta": "sometimes"}])
def test_a_beta_opt_in_that_is_not_a_boolean_is_refused(superadmin_client, existing_source, body):
    response = superadmin_client.patch(f"{SOURCES_URL}{existing_source}/", body, format="json")

    assert response.status_code == 400
    assert MarketSource.objects.get(pk=existing_source).include_beta is False


def test_opting_in_an_unknown_source_is_not_found(superadmin_client):
    response = superadmin_client.patch(f"{SOURCES_URL}999/", {"include_beta": True}, format="json")

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "market_source_not_found"


# ---- a market in the middle of a key rotation ----


def test_a_market_rotating_its_key_previews_with_both_keys_and_adding_it_pins_only_the_signer(
    superadmin_client, superadmin_user, market_server, market, market_key
):
    new_key = generate_secret_key()
    market.rotate_key(new_key)

    preview = _preview(superadmin_client).json()
    added = _add(superadmin_client, market_key.public_key.to_text())

    assert preview["signing_key"]["public_key"] == market_key.public_key.to_text()
    assert [(key["public_key"], key["status"], key["fingerprint"]) for key in preview["signing_keys"]] == [
        (market_key.public_key.to_text(), "retiring", market_key.public_key.fingerprint),
        (new_key.public_key.to_text(), "active", new_key.public_key.fingerprint),
    ]
    assert added.status_code == 201
    source = added.json()
    assert [(key["key_id"], key["market_status"]) for key in source["pinned_keys"]] == [
        (market_key.public_key.display_id, "retiring")
    ]
    [proposed] = source["proposed_keys"]
    assert proposed["key_id"] == new_key.public_key.display_id
    assert proposed["public_key"] == new_key.public_key.to_text()
    assert proposed["fingerprint"] == new_key.public_key.fingerprint
    assert proposed["endorsed_by_key_id"] == market_key.public_key.display_id
    assert proposed["proposed_at"]


@pytest.fixture
def rotating_source(superadmin_client, market_server, market, market_key):
    """A source whose market announced `new_key`: proposed, not pinned. Not queued."""
    new_key = generate_secret_key()
    market.rotate_key(new_key)
    source_id = _add(superadmin_client, market_key.public_key.to_text()).json()["id"]
    MarketSource.objects.filter(pk=source_id).update(sync_queued_at=None)
    return source_id, new_key


def _drop_new_key(document):
    """market.json as before the announcement: the retiring key active again, the new one gone."""
    document["signing_keys"] = [
        {**entry, "status": "active"} for entry in document["signing_keys"] if entry["status"] == "retiring"
    ]


def _confirm(client, source_id, public_key):
    return client.post(f"{SOURCES_URL}{source_id}/keys/confirm/", {"public_key": public_key}, format="json")


def test_confirming_a_proposed_key_pins_it_and_queues_one_sync(
    superadmin_client, superadmin_user, rotating_source, market_key, sync_stream, django_capture_on_commit_callbacks
):
    source_id, new_key = rotating_source

    with django_capture_on_commit_callbacks(execute=True):
        response = _confirm(superadmin_client, source_id, new_key.public_key.to_text())

    assert response.status_code == 200
    body = response.json()
    assert body["proposed_keys"] == []
    assert [(key["key_id"], key["market_status"]) for key in body["pinned_keys"]] == [
        (market_key.public_key.display_id, "retiring"),
        (new_key.public_key.display_id, "active"),
    ]
    assert body["sync"]["activity"] == "queued"
    assert sync_entries(sync_stream) == [{"source_id": str(source_id), "requested_by": str(superadmin_user.id)}]
    pinned = MarketSourceKey.objects.get(public_key=new_key.public_key.to_text())
    assert (pinned.status, pinned.pinned_by_id) == ("pinned", superadmin_user.id)
    assert pinned.pinned_at is not None


@pytest.mark.parametrize("which", ["never proposed", "already pinned", "withdrawn"])
def test_confirming_a_key_the_market_does_not_propose_now_is_refused(
    superadmin_client, rotating_source, market, market_key, sync_stream, which
):
    source_id, new_key = rotating_source
    key = {
        "never proposed": generate_secret_key().public_key,
        "already pinned": market_key.public_key,
        "withdrawn": new_key.public_key,
    }[which]
    if which == "withdrawn":
        market.republish(
            "market",
            _drop_new_key,
        )
        run_sync(source_id)
        MarketSource.objects.filter(pk=source_id).update(sync_queued_at=None)

    response = _confirm(superadmin_client, source_id, key.to_text())

    assert response.status_code == 409
    [error] = response.json()["errors"]
    assert (error["code"], error["detail"]) == (
        "market_key_changed",
        f"The market does not propose key {key.display_id} any more; reload the page and compare "
        "the fingerprint again.",
    )
    assert list(MarketSourceKey.objects.filter(status="pinned").values_list("public_key", flat=True)) == [
        market_key.public_key.to_text()
    ]
    assert sync_entries(sync_stream) == []


def test_confirming_past_the_most_keys_the_check_reads_is_refused(superadmin_client, rotating_source):
    source_id, new_key = rotating_source
    for _ in range(31):
        extra = generate_secret_key().public_key
        MarketSourceKey.objects.create(
            source_id=source_id, key_id=extra.display_id, public_key=extra.to_text(), pinned_at=timezone.now()
        )

    response = _confirm(superadmin_client, source_id, new_key.public_key.to_text())

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "market_key_changed"
    assert response.json()["errors"][0]["detail"] == (
        f"Key {new_key.public_key.display_id} was not confirmed: this source already pins 32 keys, the most "
        "EpicStaff checks a market with. Remove the source and add it again."
    )
    assert MarketSourceKey.objects.get(public_key=new_key.public_key.to_text()).status == "proposed"


def test_the_31st_extra_key_still_fits_under_the_check_s_limit(superadmin_client, rotating_source):
    source_id, new_key = rotating_source
    for _ in range(30):
        extra = generate_secret_key().public_key
        MarketSourceKey.objects.create(
            source_id=source_id, key_id=extra.display_id, public_key=extra.to_text(), pinned_at=timezone.now()
        )

    response = _confirm(superadmin_client, source_id, new_key.public_key.to_text())

    assert response.status_code == 200
    assert len(response.json()["pinned_keys"]) == 32


@pytest.mark.parametrize("public_key", ["", "not a key", "RW" + "!" * 54])
def test_confirming_needs_the_key_in_minisign_form(superadmin_client, rotating_source, public_key):
    source_id, new_key = rotating_source

    response = _confirm(superadmin_client, source_id, public_key)

    assert response.status_code == 400
    assert MarketSourceKey.objects.get(public_key=new_key.public_key.to_text()).status == "proposed"


def test_a_market_json_dropping_a_key_after_it_was_confirmed_does_not_unpin_it(
    superadmin_client, rotating_source, market
):
    """An older key's market.json (here one replayed from before the announcement) never retires
    a key pinned after it."""
    source_id, new_key = rotating_source
    market.republish(
        "market",
        _drop_new_key,
    )
    confirmed = _confirm(superadmin_client, source_id, new_key.public_key.to_text())
    run_sync(source_id)

    assert confirmed.status_code == 200
    row = MarketSourceKey.objects.get(public_key=new_key.public_key.to_text())
    # Pinned before the sync: a pinned key is retired only by a key pinned after it.
    assert row.status == "pinned"


def test_the_source_list_runs_the_same_queries_for_more_sources(superadmin_client, market_server, market, market_key):
    def add_rotating_source(number):
        url = f"https://market.example/m{number}/"
        source = MarketSource.objects.create(
            base_url=url,
            name=f"Market {number}",
            market_document=json.loads(market.read("market.json")),
            read_token_encrypted="sealed",
            read_token_tail="abcd",
            read_token_set_at=timezone.now(),
        )
        for status in ("pinned", "proposed"):
            key = generate_secret_key().public_key
            MarketSourceKey.objects.create(
                source=source,
                key_id=key.display_id,
                public_key=key.to_text(),
                status=status,
                pinned_at=timezone.now() if status == "pinned" else None,
                proposed_at=timezone.now() if status == "proposed" else None,
                endorsed_by_key_id="0000000000000000" if status == "proposed" else None,
            )

    add_rotating_source(1)
    with CaptureQueriesContext(connection) as one:
        assert len(superadmin_client.get(SOURCES_URL).json()) == 1
    for number in range(2, 6):
        add_rotating_source(number)
    with CaptureQueriesContext(connection) as five:
        body = superadmin_client.get(SOURCES_URL).json()

    assert len(body) == 5
    assert len(five.captured_queries) == len(one.captured_queries)
    assert all(source["read_token"]["configured"] and source["proposed_keys"] for source in body)
    assert not any("read_token_encrypted" in query["sql"] for query in five.captured_queries)


# ---- the read token's validation ----


@pytest.mark.parametrize("token", ["short-token-1234", "x" * 1023 + "=", "Ab0-._~+/Ab0-._~+/=="])
def test_a_read_token_from_sixteen_to_1024_b64token_characters_is_accepted(superadmin_client, existing_source, token):
    response = superadmin_client.put(f"{SOURCES_URL}{existing_source}/read-token/", {"read_token": token}, format="json")

    assert response.status_code == 200
    assert response.json()["read_token"]["configured"] is True


@pytest.mark.parametrize(
    "token",
    [
        "fifteen-chars-1",
        "x" * 1025,
        "has a space-0123456789",
        "has-a-newline\n0123456789",
        "has-a-colon:0123456789",
        "padding=-in-the-middle-0123",
        "ünïcödé-0123456789abcdef",
    ],
)
@pytest.mark.parametrize("endpoint", ["preview", "create", "put"])
def test_a_malformed_read_token_is_refused_without_echoing_it(
    superadmin_client, existing_source, market_server, market_key, token, endpoint
):
    requests_before = len(market_server.requests)
    if endpoint == "preview":
        response = superadmin_client.post(PREVIEW_URL, {"url": MARKET_URL, "read_token": token}, format="json")
    elif endpoint == "create":
        response = superadmin_client.post(
            SOURCES_URL,
            {"url": "https://market.example/other/", "public_key": market_key.public_key.to_text(), "read_token": token},
            format="json",
        )
    else:
        response = superadmin_client.put(f"{SOURCES_URL}{existing_source}/read-token/", {"read_token": token}, format="json")

    assert response.status_code == 400
    assert token not in response.content.decode()
    assert token.strip()[:10] not in response.content.decode()
    assert "read_token" in json.dumps(response.json())
    assert len(market_server.requests) == requests_before
    assert not MarketSource.objects.filter(read_token_set_at__isnull=False).exists()


def test_surrounding_whitespace_is_trimmed_from_a_read_token(superadmin_client, existing_source):
    response = superadmin_client.put(
        f"{SOURCES_URL}{existing_source}/read-token/", {"read_token": f"  {TOKEN}\n"}, format="json"
    )

    assert response.status_code == 200
    assert response.json()["read_token"]["tail"] == TOKEN[-4:]


# ---- the gate ----

ADMIN_MARKET_ENDPOINTS = [
    ("get", SOURCES_URL),
    ("post", SOURCES_URL),
    ("post", PREVIEW_URL),
    ("get", f"{SOURCES_URL}1/"),
    ("delete", f"{SOURCES_URL}1/"),
    ("post", f"{SOURCES_URL}1/sync/"),
    ("patch", f"{SOURCES_URL}1/"),
    ("post", f"{SOURCES_URL}1/keys/confirm/"),
    ("put", f"{SOURCES_URL}1/read-token/"),
    ("delete", f"{SOURCES_URL}1/read-token/"),
]
TOKEN = "s3cr3t-Read-Token_0123456789abcdef"
PROPOSED_KEY = generate_secret_key()
# A body a call that got through would act on: it would add a source, make it automatic, opt
# it in to beta versions, pin the proposed key or store a read token.
REFUSED_BODY = {
    "url": MARKET_URL,
    "update_policy": "automatic",
    "include_beta": True,
    "public_key": PROPOSED_KEY.public_key.to_text(),
    "read_token": TOKEN,
}


@pytest.fixture
def existing_source(superadmin_client, market_server, market_key):
    """A source that is not queued, so a Sync now queues it."""
    source_id = _add(superadmin_client, market_key.public_key.to_text()).json()["id"]
    MarketSource.objects.filter(pk=source_id).update(sync_queued_at=None)
    return source_id


@pytest.fixture
def gated_source(superadmin_client, market_server, market, market_key):
    """A source the refused calls below name, so a call that got through would change it: not
    queued, so a Sync now that got through would queue it; with a read token, which a delete
    that got through would remove; and with `PROPOSED_KEY` proposed, which a confirmation that
    got through would pin."""
    market.rotate_key(PROPOSED_KEY)
    source_id = _add(superadmin_client, market_key.public_key.to_text()).json()["id"]
    MarketSource.objects.filter(pk=source_id).update(
        sync_queued_at=None, read_token_encrypted="sealed", read_token_tail="cdef", read_token_set_at=timezone.now()
    )
    return source_id


def _untouched(source_id):
    return (
        MarketSource.objects.filter(
            pk=source_id,
            sync_queued_at__isnull=True,
            update_policy="manual",
            include_beta=False,
            read_token_encrypted="sealed",
        ).exists()
        and MarketSourceKey.objects.get(public_key=PROPOSED_KEY.public_key.to_text()).status == "proposed"
    )


def _route(url, source_id):
    return url.replace(f"{SOURCES_URL}1/", f"{SOURCES_URL}{source_id}/")


@pytest.mark.parametrize(("method", "url"), ADMIN_MARKET_ENDPOINTS)
def test_an_org_admin_is_refused(client_as, admin_acme, acme, gated_source, market_server, method, url):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    requests_before = len(market_server.requests)

    response = getattr(client, method)(_route(url, gated_source), REFUSED_BODY, format="json")

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_denied"
    assert _untouched(gated_source)
    assert len(market_server.requests) == requests_before


@pytest.mark.parametrize(("method", "url"), ADMIN_MARKET_ENDPOINTS)
def test_a_member_is_refused(client_as, member_only, acme, gated_source, market_server, method, url):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = getattr(client, method)(_route(url, gated_source), REFUSED_BODY, format="json")

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_denied"
    assert _untouched(gated_source)


@pytest.mark.parametrize(("method", "url"), ADMIN_MARKET_ENDPOINTS)
@pytest.mark.parametrize("key_type", ["superadmin user key", "system key"])
def test_api_keys_are_refused_even_a_superadmin_s(
    issue_api_key, superadmin_user, gated_source, market_server, method, url, key_type
):
    raw_key, _ = issue_api_key(user=superadmin_user) if key_type == "superadmin user key" else issue_api_key()
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)
    requests_before = len(market_server.requests)

    response = getattr(client, method)(_route(url, gated_source), REFUSED_BODY, format="json")

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_denied"
    assert _untouched(gated_source)
    assert len(market_server.requests) == requests_before


@pytest.mark.parametrize(("method", "url"), ADMIN_MARKET_ENDPOINTS)
def test_a_plugin_service_account_key_gets_nothing(weather_client, gated_source, market_server, method, url):
    requests_before = len(market_server.requests)

    response = getattr(weather_client, method)(_route(url, gated_source), REFUSED_BODY, format="json")

    assert response.status_code in (401, 403)
    assert MarketSource.objects.count() == 1 and _untouched(gated_source)
    assert len(market_server.requests) == requests_before


@pytest.mark.parametrize(("method", "url"), ADMIN_MARKET_ENDPOINTS)
def test_anonymous_callers_must_log_in(anonymous_client, method, url):
    response = getattr(anonymous_client, method)(url, format="json")

    assert response.status_code == 401
    assert response.json()["errors"][0]["code"] == "not_authenticated"


@pytest.mark.parametrize("url", [SOURCES_URL, PREVIEW_URL, STORE_URL])
def test_no_market_route_exists_while_the_platform_is_off(superadmin_client, settings, url):
    settings.PLUGINS_ENABLED = False
    reload_root_urlconf()

    assert superadmin_client.get(url).status_code == 404


def _response(content: bytes) -> httpx.Response:
    return httpx.Response(200, content=content)


def _signature_response(raw: bytes, secret_key: SecretKey, trusted_comment: str):
    signature = sign(raw, secret_key, trusted_comment=trusted_comment, untrusted_comment="test signature")
    return _response(signature.encode("ascii"))
