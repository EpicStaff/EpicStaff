"""Syncing a market source and the store it fills: only files the pinned key signed replace the
listings; any refusal answers 200 with the source `failing` and keeps the last good listings."""

import json

import httpx
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from epicstaff_plugin.contracts.market import SkippedIndexEntry
from epicstaff_plugin.market_signing import index_trusted_comment
from epicstaff_plugin.problems import Problem
from epicstaff_plugin.signing import generate_secret_key, sign
from plugins.exceptions import MarketError
from plugins.market.market_sync_service import MarketSyncService
from plugins.models import MarketListing, MarketSource

from tests.plugins_tests.market_helpers import (  # noqa: F401
    run_sync,
    MARKET_NAME,
    MarketFolder,
    flip_one_byte,
    jpeg_image,
    market,
    market_key,
    market_server,
    media_store,
    png_image,
    revoke,
    webp_image,
)
from tests.plugins_tests.package_builder import sample_manifest

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
STORE_URL = "/api/plugin-store/"
# `market add` without --summary lists the manifest's description.
SUMMARY = "Forecasts for the places your organization cares about."


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    """The market added as a source, its key pinned; not synced yet."""
    response = superadmin_client.post(
        SOURCES_URL, {"url": market_server.base_url, "public_key": market_key.public_key.to_text()}, format="json"
    )
    assert response.status_code == 201
    return response.json()["id"]


def _sync(client, source_id):
    run_sync(source_id)
    response = client.get(f"{SOURCES_URL}{source_id}/")
    assert response.status_code == 200
    return response.json()


def _store(client, **query):
    response = client.get(STORE_URL, query)
    assert response.status_code == 200
    return response.json()


def _listing_rows():
    return list(
        MarketListing.objects.order_by("plugin_identifier").values_list(
            "plugin_identifier", "latest_stable_version", "synced_at"
        )
    )


def _unlist(plugin_id):
    def change(index):
        next(plugin for plugin in index["plugins"] if plugin["id"] == plugin_id)["listed"] = False

    return change


def _for_a_newer_hook_api(plugin_id, version=None):
    """Mark `version` of `plugin_id`, or every version, as written for a hook API this EpicStaff lacks."""

    def change(index):
        plugin = next(plugin for plugin in index["plugins"] if plugin["id"] == plugin_id)
        for entry in plugin["versions"]:
            if version is None or entry["version"] == version:
                entry["platform"]["hook_api"] = 2

    return change


def _drop(plugin_id):
    def change(index):
        index["plugins"] = [plugin for plugin in index["plugins"] if plugin["id"] != plugin_id]

    return change


def _stored_skipped(source_id):
    return MarketSource.objects.values_list("skipped_entry_count", "skipped_entries").get(pk=source_id)


def test_a_good_sync_fills_the_store_with_listed_plugins_at_their_highest_stable_version(
    superadmin_client, market, source_id
):
    market.publish("weather", "0.1.0")
    market.publish("weather", "0.2.0")
    market.publish("weather", "0.3.0", channel="beta")
    market.publish("radar", "1.0.0")
    market.publish("nightly", "0.1.0", channel="beta")
    market.publish("hidden", "1.0.0")
    market.republish("index", _unlist("hidden"))

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["status"] == "ok"
    assert source["sync"]["error_code"] is None and source["sync"]["error_message"] is None
    assert source["sync"]["index_sequence"] == json.loads(market.read("index.json"))["sequence"]
    assert source["sync"]["last_success_at"] is not None
    assert source["listing_count"] == 2
    assert dict(MarketListing.objects.values_list("plugin_identifier", "latest_beta_version")) == {
        "hidden": None,
        "nightly": "0.1.0",
        "radar": None,
        "weather": "0.3.0",
    }
    store = _store(superadmin_client)
    assert store["count"] == 2
    assert store["results"] == [
        {
            "source": {"id": source_id, "name": MARKET_NAME},
            "plugin_identifier": "radar",
            "name": "Radar",
            "summary": SUMMARY,
            "publisher_name": "EpicStaff",
            "categories": [],
            "version": "1.0.0",
            "offered_version": "1.0.0",
            "offered_channel": "stable",
            "icon_url": None,
            "installed": None,
            "organization_status": None,
            "install_blocker": None,
            "index_expired": False,
        },
        {
            "source": {"id": source_id, "name": MARKET_NAME},
            "plugin_identifier": "weather",
            "name": "Weather",
            "summary": SUMMARY,
            "publisher_name": "EpicStaff",
            "categories": [],
            "version": "0.2.0",
            "offered_version": "0.2.0",
            "offered_channel": "stable",
            "icon_url": None,
            "installed": None,
            "organization_status": None,
            "install_blocker": None,
            "index_expired": False,
        },
    ]
    assert MarketListing.objects.count() == 4


def test_the_store_pages_with_page_and_page_size(superadmin_client, market, source_id):
    for plugin_id in ("alpha", "bravo", "charlie"):
        market.publish(plugin_id, "1.0.0")
    _sync(superadmin_client, source_id)

    first = _store(superadmin_client, page=1, page_size=2)
    second = _store(superadmin_client, page=2, page_size=2)

    assert first["count"] == 3
    assert [result["plugin_identifier"] for result in first["results"]] == ["alpha", "bravo"]
    assert first["next"] is not None and first["previous"] is None
    assert [result["plugin_identifier"] for result in second["results"]] == ["charlie"]
    assert second["next"] is None


def test_the_store_query_count_does_not_grow_with_its_listings(superadmin_client, market, source_id):
    market.publish("alpha", "1.0.0")
    _sync(superadmin_client, source_id)
    with CaptureQueriesContext(connection) as one_listing:
        _store(superadmin_client)
    for plugin_id in ("bravo", "charlie", "delta"):
        market.publish(plugin_id, "1.0.0")
    _sync(superadmin_client, source_id)

    with CaptureQueriesContext(connection) as four_listings:
        _store(superadmin_client)

    assert len(four_listings) == len(one_listing)


def test_one_changed_byte_in_the_index_fails_the_sync_and_keeps_the_last_good_listings(
    superadmin_client, market, source_id
):
    market.publish("weather", "0.1.0")
    good = _sync(superadmin_client, source_id)
    rows_before = _listing_rows()
    market.publish("radar", "1.0.0")
    market.write("index.json", flip_one_byte(market.read("index.json")))

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["status"] == "failing"
    assert failed["sync"]["error_code"] == "market_signature_invalid"
    assert failed["sync"]["error_message"] == (
        f"The signature of index.json does not verify with key {market.secret_key.public_key.display_id}."
    )
    assert failed["sync"]["last_success_at"] == good["sync"]["last_success_at"]
    assert failed["sync"]["last_attempt_at"] > good["sync"]["last_attempt_at"]
    assert failed["sync"]["index_sequence"] == good["sync"]["index_sequence"]
    assert _listing_rows() == rows_before
    assert [result["plugin_identifier"] for result in _store(superadmin_client)["results"]] == ["weather"]


def test_files_signed_with_a_key_that_is_not_pinned_fail_the_sync(
    superadmin_client, market_server, source_id, tmp_path_factory
):
    other = MarketFolder(tmp_path_factory.mktemp("other") / "market", generate_secret_key())
    market_server.folder = other

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["error_code"] == "market_signature_invalid"
    assert failed["sync"]["error_message"] == (
        f"market.json is signed with key {other.secret_key.public_key.display_id}, which is not trusted. "
        "If the market replaced its key and you never saw a 'New key' notice, ask its operator for the new "
        "fingerprint; you will have to remove and re-add the source."
    )
    assert MarketListing.objects.count() == 0


def test_a_key_market_json_lists_but_the_source_has_not_pinned_counts_for_nothing(
    superadmin_client, market, market_key, source_id
):
    new_key = generate_secret_key()

    def add_new_key(document):
        document["signing_keys"].append(
            {"key_id": new_key.public_key.display_id, "public_key": new_key.public_key.to_text(), "status": "active"}
        )

    market.republish("market", add_new_key)
    market.publish("weather", "0.1.0")
    market.republish("index", lambda index: None, signed_with=new_key)

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["error_code"] == "market_key_unconfirmed"
    assert failed["sync"]["error_message"] == (
        f"index.json is signed with key {new_key.public_key.display_id} ({new_key.public_key.fingerprint}), "
        "the new key the market proposed, which no Superadmin has confirmed. Confirm it on the Sources page "
        "only if the market's operator gave you this fingerprint through another channel. The last good "
        "listing is kept."
    )
    assert [key["key_id"] for key in failed["pinned_keys"]] == [market_key.public_key.display_id]
    [proposed] = failed["proposed_keys"]
    assert (proposed["public_key"], proposed["endorsed_by_key_id"]) == (
        new_key.public_key.to_text(),
        market_key.public_key.display_id,
    )
    assert MarketListing.objects.count() == 0


def test_revocations_signed_with_another_key_fail_the_sync(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    market.republish("revocations", lambda revocations: None, signed_with=generate_secret_key())

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["error_code"] == "market_signature_invalid"
    assert "revocations.json is signed with key" in failed["sync"]["error_message"]
    assert MarketListing.objects.count() == 0


def test_an_index_naming_another_market_fails_the_sync(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    market.republish("index", lambda index: index.update(market="Someone else"))

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["error_code"] == "market_invalid"
    assert failed["sync"]["error_message"] == (
        f"index.json names the market 'Someone else', but market.json names it '{MARKET_NAME}'. "
        f"index.market: is 'Someone else', but the market is '{MARKET_NAME}'."
    )
    assert MarketListing.objects.count() == 0


def test_revocations_naming_another_market_fail_the_sync_and_keep_the_listings(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    _sync(superadmin_client, source_id)
    rows_before = _listing_rows()
    market.publish("radar", "1.0.0")
    market.republish("revocations", lambda revocations: revocations.update(market="Someone else"))

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["status"] == "failing"
    assert failed["sync"]["error_code"] == "market_invalid"
    assert failed["sync"]["error_message"] == (
        f"revocations.json names the market 'Someone else', but market.json names it '{MARKET_NAME}'. "
        f"revocations.market: is 'Someone else', but the market is '{MARKET_NAME}'."
    )
    assert _listing_rows() == rows_before


def test_an_index_of_another_protocol_is_refused_with_its_own_code_and_the_listing_kept(
    superadmin_client, market, source_id
):
    market.publish("weather", "0.1.0")
    _sync(superadmin_client, source_id)
    rows_before = _listing_rows()
    document = json.loads(market.read("index.json"))
    document["protocol"] = 2
    document["sequence"] += 1
    raw = json.dumps(document).encode("utf-8")
    trusted_comment = index_trusted_comment(document["sequence"], raw)
    market.write("index.json", raw)
    market.write(
        "index.json.minisig",
        sign(raw, market.secret_key, trusted_comment=trusted_comment, untrusted_comment="test").encode("ascii"),
    )

    failed = _sync(superadmin_client, source_id)

    assert (failed["sync"]["status"], failed["sync"]["error_code"]) == ("failing", "market_protocol_unsupported")
    # Said once: the protocol problem is not repeated after the message.
    assert failed["sync"]["error_message"] == (
        "index.json uses market protocol 2; this reader supports protocol 1 only. "
        "Update EpicStaff to read this market."
    )
    assert _listing_rows() == rows_before


def test_a_plugin_the_index_drops_leaves_the_store_on_the_next_good_sync(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    market.publish("radar", "1.0.0")
    _sync(superadmin_client, source_id)
    market.republish(
        "index", lambda index: index.update(plugins=[plugin for plugin in index["plugins"] if plugin["id"] != "radar"])
    )

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["status"] == "ok"
    assert [result["plugin_identifier"] for result in _store(superadmin_client)["results"]] == ["weather"]
    assert list(MarketListing.objects.values_list("plugin_identifier", flat=True)) == ["weather"]


def test_a_newer_version_replaces_the_listed_one(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    _sync(superadmin_client, source_id)
    listing_id = MarketListing.objects.get().pk
    market.publish("weather", "0.2.0")

    _sync(superadmin_client, source_id)

    listing = MarketListing.objects.get()
    assert (listing.pk, listing.latest_stable_version) == (listing_id, "0.2.0")
    assert {version["version"] for version in listing.entry["versions"]} == {"0.1.0", "0.2.0"}


def _store_columns(plugin_identifier):
    return MarketListing.objects.values_list(
        "categories", "publisher_name", "icon_sha256", "screenshot_sha256s"
    ).get(plugin_identifier=plugin_identifier)


def test_a_sync_copies_the_categories_publisher_and_image_hashes_out_of_each_entry(
    superadmin_client, market, source_id, media_store
):
    market.publish("weather", manifest=sample_manifest(id="weather", publisher={"name": "Open Skies"}))
    market.set_listing(
        "weather",
        categories=("forecasts", "maps"),
        icon=png_image("weather icon"),
        screenshots=[jpeg_image("first"), webp_image("second")],
    )
    market.publish("radar", "1.0.0")

    _sync(superadmin_client, source_id)

    assert _store_columns("weather") == (
        ["forecasts", "maps"],
        "Open Skies",
        market.image_reference("weather", "icon")["sha256"],
        [market.image_reference("weather", "screenshot", position)["sha256"] for position in (0, 1)],
    )
    assert _store_columns("radar") == ([], "EpicStaff", None, [])


def test_the_next_sync_replaces_the_copied_columns(superadmin_client, market, source_id, media_store):
    market.publish("weather", "0.1.0")
    market.set_listing("weather", categories=("forecasts",), icon=png_image("weather icon"))
    _sync(superadmin_client, source_id)

    market.set_listing("weather", categories=("maps",), clear=frozenset({"icon"}))
    _sync(superadmin_client, source_id)

    assert _store_columns("weather") == (["maps"], "EpicStaff", None, [])


def test_a_market_that_stops_answering_fails_the_sync_and_keeps_the_listings(
    superadmin_client, market, market_server, source_id
):
    market.publish("weather", "0.1.0")
    _sync(superadmin_client, source_id)
    market_server.answers["index.json"] = httpx.Response(503)

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["error_code"] == "market_unreachable"
    assert failed["sync"]["error_message"] == (
        f"{market_server.base_url}index.json answered HTTP 503 instead of 200."
    )
    assert MarketListing.objects.count() == 1


def test_a_good_sync_after_a_failure_clears_the_failure(superadmin_client, market, market_server, source_id):
    market_server.answers["index.json"] = httpx.Response(503)
    assert _sync(superadmin_client, source_id)["sync"]["status"] == "failing"
    del market_server.answers["index.json"]

    source = _sync(superadmin_client, source_id)

    assert (source["sync"]["status"], source["sync"]["error_code"], source["sync"]["error_message"]) == (
        "ok",
        None,
        None,
    )


def test_a_plain_http_source_stops_syncing_once_development_mode_is_off(superadmin_client, settings):
    settings.PLUGINS_DEV_MODE = False
    source = MarketSource.objects.create(
        base_url="http://market.localhost/", name="Local", market_document={"name": "Local"}
    )

    failed = _sync(superadmin_client, source.pk)

    assert failed["sync"]["error_code"] == "market_url_refused"
    assert failed["sync"]["error_message"] == "The market address must start with https://."


def test_the_sync_runs_without_a_request_for_a_periodic_job(market, market_server, source_id):
    market.publish("weather", "0.1.0")

    MarketSyncService().sync(MarketSource.objects.get(pk=source_id), actor=None)

    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"
    assert MarketListing.objects.count() == 1


def test_a_source_removed_while_its_files_download_gets_nothing_written(market, market_server, source_id):
    market.publish("weather", "0.1.0")
    last_file = "revocations.json.minisig"

    def remove_the_source_then_answer(request):
        MarketSource.objects.filter(pk=source_id).delete()
        return httpx.Response(200, content=market.read(last_file))

    market_server.answers[last_file] = remove_the_source_then_answer

    with pytest.raises(MarketError) as raised:
        MarketSyncService().sync(MarketSource.objects.get(pk=source_id), actor=None)

    assert raised.value.default_code == "market_source_not_found"
    assert market_server.requested_names[-1] == last_file
    assert (MarketSource.objects.count(), MarketListing.objects.count()) == (0, 0)


def test_a_failed_sync_of_a_source_removed_meanwhile_stores_nothing(market_server, source_id):
    stale = MarketSource.objects.get(pk=source_id)
    MarketSource.objects.filter(pk=source_id).delete()

    with pytest.raises(MarketError) as raised:
        MarketSyncService().sync(stale, actor=None)

    assert raised.value.default_code == "market_source_not_found"
    assert MarketSource.objects.count() == 0


def test_a_sync_that_runs_out_of_time_is_failing_and_says_so(superadmin_client, market_server, source_id, monkeypatch):
    monkeypatch.setattr("plugins.market.market_fetcher.OPERATION_DEADLINE_SECONDS", 0)

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["error_code"] == "market_unreachable"
    assert failed["sync"]["error_message"] == (
        f"Reading the market took longer than 0 seconds in all; EpicStaff stopped at "
        f"{market_server.base_url}market.json."
    )


# ---- index entries this EpicStaff cannot read ----

NEWER_HOOK_API_PROBLEM = "Input should be 1"


def test_a_plugin_made_for_a_newer_epicstaff_is_skipped_and_the_others_are_listed(
    superadmin_client, market, source_id
):
    market.publish("weather", "0.1.0")
    market.publish("newer", "1.0.0")
    market.publish("radar", "1.0.0")
    market.republish_unreadable_index(_for_a_newer_hook_api("newer"))

    source = _sync(superadmin_client, source_id)

    expected = [
        {
            "plugin_id": "newer",
            "version": None,
            "whole_plugin": True,
            "problems": [
                {"loc": "index.plugins[1].versions[0].platform.hook_api", "message": NEWER_HOOK_API_PROBLEM}
            ],
        }
    ]
    assert source["sync"]["status"] == "ok"
    assert source["sync"]["error_code"] is None
    assert (source["sync"]["skipped_entry_count"], source["sync"]["skipped_entries"]) == (1, expected)
    assert _stored_skipped(source_id) == (1, expected)
    assert source["listing_count"] == 2
    assert [result["plugin_identifier"] for result in _store(superadmin_client)["results"]] == ["radar", "weather"]
    assert not MarketListing.objects.filter(plugin_identifier="newer").exists()


def test_one_version_made_for_a_newer_epicstaff_is_skipped_and_its_plugin_listed_at_the_previous_one(
    superadmin_client, market, source_id
):
    market.publish("weather", "0.1.0")
    market.publish("weather", "0.2.0")
    market.republish_unreadable_index(_for_a_newer_hook_api("weather", "0.2.0"))

    source = _sync(superadmin_client, source_id)

    assert source["sync"]["skipped_entries"] == [
        {
            "plugin_id": "weather",
            "version": "0.2.0",
            "whole_plugin": False,
            "problems": [
                {"loc": "index.plugins[0].versions[0].platform.hook_api", "message": NEWER_HOOK_API_PROBLEM}
            ],
        }
    ]
    [listing] = _store(superadmin_client)["results"]
    assert (listing["plugin_identifier"], listing["version"]) == ("weather", "0.1.0")
    assert [version["version"] for version in MarketListing.objects.get().entry["versions"]] == ["0.1.0"]


def _add_unreadable_plugins(count):
    """An index change adding `eleven-versions`, every one of its 11 versions written for a newer
    hook API, then `count - 1` more such plugins (`newer-00`, ...) of one version each."""

    def change(index):
        [weather] = index["plugins"]
        template = weather["versions"][0]
        newer_platform = {**template["platform"], "hook_api": 2}
        eleven_versions = {
            **weather,
            "id": "eleven-versions",
            "versions": [
                {**template, "version": f"0.{minor}.0", "platform": newer_platform} for minor in range(1, 12)
            ],
        }
        others = [
            {**weather, "id": f"newer-{number:02d}", "versions": [{**template, "platform": newer_platform}]}
            for number in range(count - 1)
        ]
        index["plugins"] += [eleven_versions, *others]

    return change


def test_a_sync_stores_the_total_the_sdk_counted_and_the_50_entries_it_detailed(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    market.republish_unreadable_index(_add_unreadable_plugins(60))

    sync = _sync(superadmin_client, source_id)["sync"]

    assert sync["status"] == "ok"
    assert sync["skipped_entry_count"] == 60
    assert len(sync["skipped_entries"]) == 50
    first, *_, last = sync["skipped_entries"]
    assert first["plugin_id"] == "eleven-versions"
    assert [problem["loc"] for problem in first["problems"]] == [
        *[f"index.plugins[1].versions[{position}].platform.hook_api" for position in range(10)],
        "index.plugins[1]",
    ]
    assert first["problems"][-1]["message"] == "and 1 more"
    assert last["plugin_id"] == "newer-48"
    assert _stored_skipped(source_id) == (60, sync["skipped_entries"])
    assert [result["plugin_identifier"] for result in _store(superadmin_client)["results"]] == ["weather"]


def test_remembering_skipped_entries_stores_the_given_total_caps_entries_and_problems_and_cuts_long_text():
    long_problem = Problem("index." + "l" * 300, "m" * 600)
    problem = Problem("index.plugins[0].id", "String should match pattern")
    entries = [
        SkippedIndexEntry(plugin_id="p" * 300, version="v" * 300, whole_plugin=False, problems=(long_problem,)),
        SkippedIndexEntry(plugin_id=None, version=None, whole_plugin=True, problems=(problem,) * 11),
        SkippedIndexEntry(plugin_id=None, version=None, whole_plugin=True, problems=(problem,) * 12),
        *[SkippedIndexEntry(plugin_id="weather", version="0.1.0", whole_plugin=False, problems=())] * 48,
    ]
    source = MarketSource()

    source.remember_skipped_entries(75, entries)

    assert source.skipped_entry_count == 75
    assert len(source.skipped_entries) == 50
    assert source.skipped_entries[0] == {
        "plugin_id": "p" * 200,
        "version": "v" * 200,
        "whole_plugin": False,
        "problems": [{"loc": "index." + "l" * 194, "message": "m" * 500}],
    }
    expected_problems = [{"loc": "index.plugins[0].id", "message": "String should match pattern"}] * 11
    assert source.skipped_entries[1]["problems"] == expected_problems
    assert source.skipped_entries[2]["problems"] == expected_problems


def test_a_failed_sync_keeps_what_the_last_good_sync_skipped(superadmin_client, market, market_server, source_id):
    market.publish("weather", "0.1.0")
    market.publish("newer", "1.0.0")
    market.republish_unreadable_index(_for_a_newer_hook_api("newer"))
    good = _sync(superadmin_client, source_id)
    assert good["sync"]["skipped_entry_count"] == 1
    market_server.answers["index.json"] = httpx.Response(503)

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["status"] == "failing"
    assert (failed["sync"]["skipped_entry_count"], failed["sync"]["skipped_entries"]) == (
        1,
        good["sync"]["skipped_entries"],
    )
    assert _stored_skipped(source_id) == (1, good["sync"]["skipped_entries"])


def test_a_clean_sync_clears_what_an_earlier_sync_skipped(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    market.publish("newer", "1.0.0")
    market.republish_unreadable_index(_for_a_newer_hook_api("newer"))
    assert _sync(superadmin_client, source_id)["sync"]["skipped_entry_count"] == 1
    market.republish("index", _drop("newer"))

    source = _sync(superadmin_client, source_id)

    assert (source["sync"]["skipped_entry_count"], source["sync"]["skipped_entries"]) == (0, [])
    assert _stored_skipped(source_id) == (0, [])


# ---- market text a database column cannot hold: NUL and other control characters ----


def test_a_skipped_entry_whose_id_and_keys_hold_a_nul_is_stored_with_the_nul_written_out(
    superadmin_client, market, source_id
):
    market.publish("weather", "0.1.0")

    def add_a_plugin_with_nul_characters(index):
        [weather] = index["plugins"]
        version = weather["versions"][0]
        index["plugins"].append(
            {**weather, "id": "\u0000x", "versions": [{**version, "platform": {**version["platform"], "\u0000": 1}}]}
        )

    market.republish_unreadable_index(add_a_plugin_with_nul_characters)

    source = _sync(superadmin_client, source_id)

    expected = [
        {
            "plugin_id": None,
            "version": None,
            "whole_plugin": True,
            "problems": [
                {"loc": "index.plugins[1].id", "message": "String should match pattern '^[a-z][a-z0-9-]{0,30}[a-z0-9]$'"},
                {"loc": "index.plugins[1].versions[0].platform.\\u0000", "message": "Extra inputs are not permitted"},
            ],
        }
    ]
    assert source["sync"]["status"] == "ok"
    assert (source["sync"]["skipped_entry_count"], source["sync"]["skipped_entries"]) == (1, expected)
    assert _stored_skipped(source_id) == (1, expected)
    assert [result["plugin_identifier"] for result in _store(superadmin_client)["results"]] == ["weather"]


def test_a_refusal_quoting_a_nul_from_the_index_is_stored_printable_and_answers_200(
    superadmin_client, market, source_id
):
    market.publish("weather", "0.1.0")
    good = _sync(superadmin_client, source_id)
    document = json.loads(market.read("index.json"))
    sequence = document["sequence"] + 1
    rest = json.dumps({**document, "sequence": sequence})[1:]
    # A key repeated in the file: json.dumps cannot write one, so the text is put together by hand.
    market.sign_index_by_hand(('{"\\u0000": 1, "\\u0000": 2, ' + rest).encode("utf-8"), sequence)

    failed = _sync(superadmin_client, source_id)

    expected_message = (
        "index.json is not valid JSON. index: index.json is not valid JSON: the key '\\x00' appears more than once."
    )
    assert failed["sync"]["status"] == "failing"
    assert failed["sync"]["error_code"] == "market_invalid"
    assert failed["sync"]["error_message"] == expected_message
    assert MarketSource.objects.get(pk=source_id).sync_error_message == expected_message
    assert failed["sync"]["index_sequence"] == good["sync"]["index_sequence"]


# ---- an older file served again ----


def test_an_older_index_served_again_fails_the_sync_and_keeps_the_last_good_listings(
    superadmin_client, market, source_id, log_messages
):
    market.publish("weather", "0.1.0")
    older = market.snapshot("index")
    market.publish("weather", "0.2.0")
    newer_sequence = _sync(superadmin_client, source_id)["sync"]["index_sequence"]
    rows_before = _listing_rows()
    market.restore(older)

    failed = _sync(superadmin_client, source_id)

    older_sequence = json.loads(older["index.json"])["sequence"]
    assert failed["sync"]["status"] == "failing"
    assert failed["sync"]["error_code"] == "market_rolled_back"
    assert failed["sync"]["error_message"].startswith(
        f"The market served index.json with sequence {older_sequence}, lower than {newer_sequence},"
    )
    assert failed["sync"]["index_sequence"] == newer_sequence
    assert _listing_rows() == rows_before
    assert _store(superadmin_client)["results"][0]["version"] == "0.2.0"
    assert any(line.endswith("code=market_rolled_back") for line in log_messages)


def test_revocations_older_than_the_index_names_fail_the_sync_and_keep_the_last_good_state(
    superadmin_client, market, source_id, log_messages
):
    market.publish("weather", "0.1.0")
    older = market.snapshot("revocations")
    market.republish("revocations", revoke("weather", ["0.1.0"]))
    _sync(superadmin_client, source_id)
    stored = MarketSource.objects.values_list("index_sequence", "revocations_sequence", "revocations").get(
        pk=source_id
    )
    rows_before = _listing_rows()
    market.restore(older)

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["status"] == "failing"
    assert failed["sync"]["error_code"] == "market_rolled_back"
    assert failed["sync"]["error_message"].startswith("revocations.json sequence 1 is older than the 2 the index names")
    assert MarketSource.objects.values_list("index_sequence", "revocations_sequence", "revocations").get(
        pk=source_id
    ) == stored
    assert _listing_rows() == rows_before
    assert any(line.endswith("code=market_rolled_back") for line in log_messages)


def test_revocations_older_than_the_last_accepted_fail_the_sync_even_when_the_index_names_them(
    superadmin_client, market, source_id
):
    market.publish("weather", "0.1.0")
    older = market.snapshot("revocations")
    market.republish("revocations", revoke("weather", ["0.1.0"]))
    _sync(superadmin_client, source_id)
    stored = MarketSource.objects.values_list("revocations_sequence", "revocations").get(pk=source_id)
    market.restore(older)
    # A newer index, signed with the market's key, that names the older list.
    market.republish("index", lambda index: index.update(revocations_sequence=1))

    failed = _sync(superadmin_client, source_id)

    assert failed["sync"]["error_code"] == "market_rolled_back"
    assert "revocations.json with sequence 1, lower than 2" in failed["sync"]["error_message"]
    assert MarketSource.objects.values_list("revocations_sequence", "revocations").get(pk=source_id) == stored


def test_revocations_newer_than_the_index_names_are_accepted(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    market.republish("revocations", revoke("weather", ["0.1.0"]), index_names_it=False)

    synced = _sync(superadmin_client, source_id)

    assert synced["sync"]["status"] == "ok"
    source = MarketSource.objects.get(pk=source_id)
    assert source.revocations_sequence == 2
    assert [revocation["plugin_id"] for revocation in source.revocations] == ["weather"]


def test_a_first_sync_serving_an_older_index_than_the_one_verified_at_the_addition_is_refused(
    superadmin_client, market, market_server, market_key
):
    market.publish("weather", "0.1.0")
    older = market.snapshot("index")
    market.publish("weather", "0.2.0")
    response = superadmin_client.post(
        SOURCES_URL, {"url": market_server.base_url, "public_key": market_key.public_key.to_text()}, format="json"
    )
    added_sequence = json.loads(market.read("index.json"))["sequence"]
    market.restore(older)

    failed = _sync(superadmin_client, response.json()["id"])

    assert failed["sync"]["error_code"] == "market_rolled_back"
    assert f"lower than {added_sequence}" in failed["sync"]["error_message"]
    assert MarketListing.objects.count() == 0


def test_the_same_files_served_again_sync_fine(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    first = _sync(superadmin_client, source_id)

    again = _sync(superadmin_client, source_id)

    assert again["sync"]["status"] == "ok"
    assert again["sync"]["index_sequence"] == first["sync"]["index_sequence"]


def test_a_sync_stores_the_market_s_revocations_and_the_next_one_replaces_them(superadmin_client, market, source_id):
    market.publish("weather", "0.1.0")
    market.republish("revocations", revoke("weather", ["0.1.0"], replacement_version="0.1.1"))
    market.republish("revocations", revoke("radar", "*", reason="Discontinued."))
    _sync(superadmin_client, source_id)

    assert MarketSource.objects.get(pk=source_id).revocations == [
        {
            "plugin_id": "weather",
            "versions": ["0.1.0"],
            "reason": "A flaw lets it read other organizations' data.",
            "revoked_at": "2026-11-01T12:00:00Z",
            "replacement_version": "0.1.1",
        },
        {
            "plugin_id": "radar",
            "versions": "*",
            "reason": "Discontinued.",
            "revoked_at": "2026-11-01T12:00:00Z",
            "replacement_version": None,
        },
    ]

    def clear(document):
        document["revocations"] = []

    market.republish("revocations", clear)
    _sync(superadmin_client, source_id)

    assert MarketSource.objects.get(pk=source_id).revocations == []
