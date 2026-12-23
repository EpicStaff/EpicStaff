"""A market source's beta versions: offered only once a Superadmin opts the source in, then listed,
installable and offered as updates, never installed by an automatic update; opting out leaves an
installed beta running and offers the next stable version.

Driven through a really signed market folder (the SDK's `add_package(..., channel="beta")`), the
real sync, Store, install and approval; only the package bucket and the market's transport are
replaced.
"""

import json

import pytest
from django.utils import timezone
from epicstaff_plugin.contracts.market import IndexPlugin
from plugins.exceptions import MarketListingChangedError
from plugins.market.market_install_service import MarketInstallService
from plugins.market.market_sync_job import MarketSyncJob
from plugins.market.store_catalogue import StoreCatalogue, StoreFilters
from plugins.market.market_updates import newest_update
from plugins.models import MarketListing, MarketSource, Plugin, PluginAutomaticUpdateAttempt, PluginPackage
from plugins.models.market import bound_listing_filter, store_listing_filter
from plugins.serializers.plugin_store import StoreListingSerializer

from tests.plugins_tests.conftest import mark_running
from tests.plugins_tests.market_helpers import (  # noqa: F401 (fixtures)
    STORE_INSTALL_URL,
    SOURCES_URL,
    add_source,
    deprecate,
    install_and_approve,
    market,
    market_key,
    market_server,
    package_path,
    run_sync,
    set_include_beta,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

STORE_URL = "/api/plugin-store/"
FACETS_URL = "/api/plugin-store/facets/"
PLUGINS_URL = "/api/admin/plugins/"


def _page_url(source_id, plugin_identifier="weather"):
    return f"{STORE_URL}{source_id}/{plugin_identifier}/"


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    return add_source(superadmin_client, market_key)


@pytest.fixture
def member_client(client_as, member_only, acme):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.pk))
    return client


def _synced(source_id):
    run_sync(source_id)
    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"


def _install(client, source_id, version, plugin_identifier="weather"):
    return client.post(
        STORE_INSTALL_URL,
        {"source_id": source_id, "plugin_identifier": plugin_identifier, "version": version},
        format="json",
    )


def _rows(client):
    response = client.get(STORE_URL)
    assert response.status_code == 200, response.content
    return {row["plugin_identifier"]: row for row in response.json()["results"]}


def _market_update(client, identifier="weather"):
    return client.get(f"{PLUGINS_URL}{identifier}/").json()["market_update"]


def _current_version(identifier="weather"):
    return Plugin.objects.select_related("current_package").get(identifier=identifier).current_package.version


class _NoAutomaticUpdates:
    def run(self, source_id):
        pass


def _synced_without_automatic_updates(source_id):
    """A sync that leaves out its automatic updates, so the offer it leaves can be read."""
    run_sync(source_id, job=MarketSyncJob(automatic_updates=_NoAutomaticUpdates()))
    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"


def _requests(market_server, version, plugin_id="weather"):
    return market_server.requested_names.count(package_path(plugin_id, version))


@pytest.fixture
def weather_with_beta(market, source_id):
    """Weather 1.0.0 stable and 1.1.0-beta.1; Radar with only 0.1.0-beta.1; synced."""
    market.publish("weather", "1.0.0")
    market.publish("weather", "1.1.0-beta.1", channel="beta")
    market.publish("radar", "0.1.0-beta.1", channel="beta")
    _synced(source_id)
    return source_id


# ---- which listings a source offers ----


@pytest.mark.parametrize(
    ("listed", "stable", "beta", "include_beta", "in_store", "offers_a_version"),
    [
        (True, "1.0.0", None, False, True, True),
        (True, "1.0.0", "1.1.0-beta.1", False, True, True),
        (True, None, "1.1.0-beta.1", False, False, False),
        (True, None, "1.1.0-beta.1", True, True, True),
        (False, "1.0.0", None, False, False, True),
        (False, None, "1.1.0-beta.1", True, False, True),
        (False, None, "1.1.0-beta.1", False, False, False),
        (True, None, None, True, False, False),
    ],
)
def test_the_store_shows_a_listed_plugin_with_an_offered_version_and_updates_ignore_listed(
    listed, stable, beta, include_beta, in_store, offers_a_version
):
    source = MarketSource.objects.create(
        base_url="https://market.example/", name="Market", market_document={}, include_beta=include_beta
    )
    MarketListing.objects.create(
        source=source,
        plugin_identifier="weather",
        name="Weather",
        summary="Forecasts.",
        listed=listed,
        latest_stable_version=stable,
        latest_beta_version=beta,
        publisher_name="Open Skies",
        entry={},
        synced_at=timezone.now(),
    )

    assert MarketListing.objects.filter(store_listing_filter()).exists() is in_store
    assert MarketListing.objects.filter(bound_listing_filter()).exists() is offers_a_version
    assert MarketSource.objects.with_admin_details().get().listing_count == (1 if in_store else 0)


@pytest.mark.parametrize(
    ("latest_approved", "channels", "expected"),
    [
        ("1.0.0", ("stable",), ("1.0.1", "stable")),
        ("1.0.0", ("stable", "beta"), ("1.1.0-beta.1", "beta")),
        ("1.1.0-beta.1", ("stable",), None),
        ("1.1.0-beta.1", ("stable", "beta"), None),
        ("1.0.1", ("stable",), None),
    ],
)
def test_the_update_rule_offers_only_versions_on_the_channels_it_is_given(
    market, latest_approved, channels, expected
):
    market.publish("weather", "1.0.0")
    market.publish("weather", "1.0.1")
    market.publish("weather", "1.1.0-beta.1", channel="beta")
    [entry] = json.loads(market.read("index.json"))["plugins"]

    update = newest_update(
        IndexPlugin.model_validate(entry), MarketSource(revocations=[]), latest_approved, timezone.now(), channels
    )

    assert ((update.version, update.channel) if update else None) == expected


# ---- the Store ----


def test_a_source_not_opted_in_shows_only_stable_versions(member_client, weather_with_beta):
    rows = _rows(member_client)

    assert list(rows) == ["weather"]
    assert (rows["weather"]["version"], rows["weather"]["offered_version"], rows["weather"]["offered_channel"]) == (
        "1.0.0",
        "1.0.0",
        "stable",
    )
    page = member_client.get(_page_url(weather_with_beta)).json()
    assert [(version["version"], version["channel"]) for version in page["versions"]] == [("1.0.0", "stable")]
    assert (page["installable_version"], page["release"]["channel"]) == ("1.0.0", "stable")
    assert member_client.get(_page_url(weather_with_beta, "radar")).status_code == 404


def test_an_opted_in_source_lists_its_beta_versions_marked_beta(
    superadmin_client, member_client, weather_with_beta
):
    set_include_beta(superadmin_client, weather_with_beta, True)

    rows = _rows(member_client)

    assert list(rows) == ["radar", "weather"]
    assert (rows["weather"]["version"], rows["weather"]["offered_version"], rows["weather"]["offered_channel"]) == (
        "1.0.0",
        "1.1.0-beta.1",
        "beta",
    )
    assert (rows["radar"]["version"], rows["radar"]["offered_version"], rows["radar"]["offered_channel"]) == (
        None,
        "0.1.0-beta.1",
        "beta",
    )
    page = member_client.get(_page_url(weather_with_beta)).json()
    assert [(version["version"], version["channel"]) for version in page["versions"]] == [
        ("1.1.0-beta.1", "beta"),
        ("1.0.0", "stable"),
    ]
    assert (page["installable_version"], page["release"]["channel"]) == ("1.1.0-beta.1", "beta")
    assert (page["offered_version"], page["offered_channel"]) == ("1.1.0-beta.1", "beta")
    [facet] = member_client.get(FACETS_URL).json()["sources"]
    assert facet["listing_count"] == 2
    assert superadmin_client.get(f"{SOURCES_URL}{weather_with_beta}/").json()["listing_count"] == 2


@pytest.mark.parametrize(
    ("versions", "deprecated", "offered"),
    [
        ([("1.1.0", "stable"), ("1.1.0-beta.1", "beta")], [], ("1.1.0", "stable")),
        ([("1.0.0", "stable"), ("1.0.1-rc.1", "beta")], [], ("1.0.1-rc.1", "beta")),
        ([("1.0.0", "stable"), ("1.1.0-beta.1", "beta")], ["1.1.0-beta.1"], ("1.0.0", "stable")),
        ([("0.1.0-beta.1", "beta")], [], ("0.1.0-beta.1", "beta")),
    ],
    ids=["a stable final beats its beta", "a newer beta", "a deprecated beta", "beta only"],
)
def test_on_an_opted_in_source_the_row_and_the_page_offer_the_same_version_and_its_channel(
    superadmin_client, member_client, market, source_id, versions, deprecated, offered
):
    for version, channel in versions:
        market.publish("weather", version, channel=channel)
    for version in deprecated:
        market.republish("index", deprecate("weather", version, "Do not use."))
    _synced(source_id)
    set_include_beta(superadmin_client, source_id, True)

    row = _rows(member_client)["weather"]
    page = member_client.get(_page_url(source_id)).json()

    assert (row["offered_version"], row["offered_channel"]) == offered
    assert (page["offered_version"], page["offered_channel"]) == offered


# ---- installing ----


def test_installing_a_beta_from_a_source_not_opted_in_is_refused_before_any_download(
    superadmin_client, weather_with_beta, market_server
):
    response = _install(superadmin_client, weather_with_beta, "1.1.0-beta.1")

    assert response.status_code == 409, response.content
    assert response.json()["errors"][0]["code"] == "market_listing_changed"
    assert _requests(market_server, "1.1.0-beta.1") == 0
    assert not PluginPackage.objects.exists()


@pytest.mark.parametrize(("version", "channel"), [("1.1.0-beta.1", "beta"), ("1.0.0", "stable")])
def test_an_opted_in_source_installs_a_version_and_its_review_says_its_channel(
    superadmin_client, weather_with_beta, version, channel
):
    set_include_beta(superadmin_client, weather_with_beta, True)

    response = _install(superadmin_client, weather_with_beta, version)

    assert response.status_code == 201, response.content
    assert (response.json()["version"], response.json()["market_channel"]) == (version, channel)
    assert PluginPackage.objects.get().market_channel == channel


def test_an_uploaded_package_has_no_channel(superadmin_client, running_plugin):
    running_plugin()
    package = PluginPackage.objects.get()
    review = superadmin_client.get(f"{PLUGINS_URL}packages/{package.pk}/review/").json()

    assert (package.market_channel, review["market_channel"]) == (None, None)


# ---- updates ----


@pytest.fixture
def weather_installed(superadmin_client, market, source_id, django_capture_on_commit_callbacks):
    """Weather 1.0.0 installed from the source, running."""
    market.publish("weather", "1.0.0")
    _synced(source_id)
    install_and_approve(superadmin_client, source_id, "1.0.0", django_capture_on_commit_callbacks)
    mark_running(Plugin.objects.get(identifier="weather"))
    return source_id


def test_the_update_offer_considers_beta_versions_only_on_an_opted_in_source(
    superadmin_client, market, weather_installed
):
    market.publish("weather", "1.0.1")
    market.publish("weather", "1.1.0-beta.1", channel="beta")
    _synced(weather_installed)

    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["channel"]) == ("1.0.1", "stable")

    set_include_beta(superadmin_client, weather_installed, True)

    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["channel"], offered["will_install_automatically"]) == (
        "1.1.0-beta.1",
        "beta",
        False,
    )


@pytest.fixture
def automatic_with_beta(superadmin_client, weather_installed):
    response = superadmin_client.patch(
        f"{SOURCES_URL}{weather_installed}/", {"update_policy": "automatic", "include_beta": True}, format="json"
    )
    assert response.status_code == 200, response.content
    return weather_installed


def test_an_automatic_update_installs_the_newest_stable_and_leaves_a_newer_beta_to_a_person(
    superadmin_client, market, automatic_with_beta, market_server, django_capture_on_commit_callbacks
):
    market.publish("weather", "1.0.1")
    market.publish("weather", "1.1.0-beta.2", channel="beta")

    with django_capture_on_commit_callbacks(execute=True):
        _synced(automatic_with_beta)

    assert _current_version() == "1.0.1"
    assert _requests(market_server, "1.1.0-beta.2") == 0
    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["channel"], offered["will_install_automatically"]) == (
        "1.1.0-beta.2",
        "beta",
        False,
    )


def test_an_automatic_update_installs_nothing_when_only_a_beta_is_newer(
    superadmin_client, market, automatic_with_beta, market_server, django_capture_on_commit_callbacks
):
    market.publish("weather", "1.1.0-beta.1", channel="beta")

    with django_capture_on_commit_callbacks(execute=True):
        _synced(automatic_with_beta)

    assert _current_version() == "1.0.0"
    assert _requests(market_server, "1.1.0-beta.1") == 0
    assert not PluginAutomaticUpdateAttempt.objects.exists()
    assert _market_update(superadmin_client)["version"] == "1.1.0-beta.1"


def test_the_install_refuses_an_automatic_update_to_a_beta_even_on_an_opted_in_source(
    market, automatic_with_beta, market_server
):
    market.publish("weather", "1.1.0-beta.1", channel="beta")
    _synced(automatic_with_beta)

    with pytest.raises(MarketListingChangedError):
        MarketInstallService().install(automatic_with_beta, "weather", "1.1.0-beta.1", None, automatic=True)

    assert _requests(market_server, "1.1.0-beta.1") == 0


def test_opting_out_keeps_an_installed_beta_running_and_offers_the_next_stable_version(
    superadmin_client, market, source_id, django_capture_on_commit_callbacks
):
    market.publish("weather", "1.0.0")
    market.publish("weather", "1.1.0-beta.1", channel="beta")
    _synced(source_id)
    set_include_beta(superadmin_client, source_id, True)
    install_and_approve(superadmin_client, source_id, "1.1.0-beta.1", django_capture_on_commit_callbacks)

    set_include_beta(superadmin_client, source_id, False)
    market.publish("weather", "1.1.0-beta.2", channel="beta")
    _synced(source_id)

    assert _current_version() == "1.1.0-beta.1"
    assert _market_update(superadmin_client) is None

    market.publish("weather", "1.1.0")
    _synced(source_id)

    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["channel"]) == ("1.1.0", "stable")


# ---- turning beta on brings listings stored before the source recorded its beta versions ----


def test_turning_beta_on_queues_a_sync_that_brings_a_plugin_with_only_beta_versions(
    superadmin_client, member_client, weather_with_beta, django_capture_on_commit_callbacks
):
    # As migration 0025 leaves a listing stored before it: no beta version recorded.
    MarketListing.objects.update(latest_beta_version=None)

    with django_capture_on_commit_callbacks(execute=True):
        set_include_beta(superadmin_client, weather_with_beta, True)

    assert MarketSource.objects.get(pk=weather_with_beta).sync_queued_at is not None
    assert list(_rows(member_client)) == ["weather"]
    MarketSyncJob().run(weather_with_beta, requested_by=None)
    assert list(_rows(member_client)) == ["radar", "weather"]


# ---- what an automatic source would install instead of a beta offer ----


def test_a_beta_offer_on_an_automatic_source_names_the_stable_release_a_sync_would_install(
    superadmin_client, market, automatic_with_beta
):
    market.publish("weather", "1.0.1")
    market.publish("weather", "1.1.0-beta.2", channel="beta")
    _synced_without_automatic_updates(automatic_with_beta)

    offered = _market_update(superadmin_client)

    assert (offered["version"], offered["channel"], offered["automatic"], offered["will_install_automatically"]) == (
        "1.1.0-beta.2",
        "beta",
        None,
        False,
    )
    stable = offered["automatic_stable"]
    assert set(stable) == {"version", "channel", "released_at", "index_expired", "automatic", "will_install_automatically"}
    assert (stable["version"], stable["channel"], stable["index_expired"], stable["automatic"]) == (
        "1.0.1",
        "stable",
        False,
        None,
    )
    assert stable["will_install_automatically"] is True


def test_an_automatic_attempt_shows_on_the_stable_release_it_concerns(superadmin_client, market, automatic_with_beta):
    market.publish("weather", "1.0.1")
    market.publish("weather", "1.1.0-beta.2", channel="beta")
    _synced_without_automatic_updates(automatic_with_beta)
    PluginAutomaticUpdateAttempt.objects.create(
        plugin=Plugin.objects.get(identifier="weather"),
        version="1.0.1",
        outcome="held",
        reasons=["user_permissions"],
        attempted_at=timezone.now(),
    )

    offered = _market_update(superadmin_client)

    assert offered["automatic"] is None
    attempt = offered["automatic_stable"]["automatic"]
    assert (attempt["outcome"], attempt["reasons"]) == ("held", ["user_permissions"])
    assert offered["automatic_stable"]["will_install_automatically"] is False


@pytest.mark.parametrize(
    ("policy", "published", "automatic_stable"),
    [
        ("manual", [("1.0.1", "stable"), ("1.1.0-beta.1", "beta")], None),
        ("automatic", [("1.1.0-beta.1", "beta")], None),
        ("automatic", [("1.0.1", "stable")], None),
    ],
    ids=["manual source", "no stable release newer", "the offer is the stable release"],
)
def test_automatic_stable_is_only_on_an_automatic_offer_a_sync_may_not_install(
    superadmin_client, market, weather_installed, policy, published, automatic_stable
):
    superadmin_client.patch(
        f"{SOURCES_URL}{weather_installed}/", {"update_policy": policy, "include_beta": True}, format="json"
    )
    for version, channel in published:
        market.publish("weather", version, channel=channel)
    _synced_without_automatic_updates(weather_installed)

    assert _market_update(superadmin_client)["automatic_stable"] == automatic_stable


# ---- a pre-release is never installed automatically, whatever its channel says ----


@pytest.fixture
def automatic(superadmin_client, weather_installed):
    response = superadmin_client.patch(f"{SOURCES_URL}{weather_installed}/", {"update_policy": "automatic"}, format="json")
    assert response.status_code == 200, response.content
    return weather_installed


def test_a_pre_release_labelled_stable_is_offered_but_never_installed_automatically(
    superadmin_client, market, automatic, market_server, django_capture_on_commit_callbacks
):
    market.publish("weather", "1.1.0-rc.1")

    with django_capture_on_commit_callbacks(execute=True):
        _synced(automatic)

    assert _current_version() == "1.0.0"
    assert _requests(market_server, "1.1.0-rc.1") == 0
    offered = _market_update(superadmin_client)
    assert (offered["version"], offered["channel"], offered["will_install_automatically"]) == (
        "1.1.0-rc.1",
        "stable",
        False,
    )
    assert offered["automatic_stable"] is None


def test_an_automatic_update_installs_the_newest_release_below_a_pre_release_labelled_stable(
    market, automatic, market_server, django_capture_on_commit_callbacks
):
    market.publish("weather", "1.0.1")
    market.publish("weather", "1.1.0-rc.1")

    with django_capture_on_commit_callbacks(execute=True):
        _synced(automatic)

    assert _current_version() == "1.0.1"
    assert _requests(market_server, "1.1.0-rc.1") == 0


def test_the_install_refuses_an_automatic_update_to_a_pre_release_labelled_stable(market, automatic, market_server):
    market.publish("weather", "1.1.0-rc.1")
    _synced(automatic)

    with pytest.raises(MarketListingChangedError):
        MarketInstallService().install(automatic, "weather", "1.1.0-rc.1", None, automatic=True)

    assert _requests(market_server, "1.1.0-rc.1") == 0


# ---- the Store list survives a listing that vanished or reads oddly ----


def test_a_row_whose_listing_vanished_after_the_page_was_read_is_left_out(weather_with_beta):
    catalogue = StoreCatalogue()
    MarketSource.objects.filter(pk=weather_with_beta).update(include_beta=True)
    page = list(catalogue.listings(StoreFilters(), None))
    MarketListing.objects.filter(plugin_identifier="radar").delete()

    catalogue.decorate_page(page, None, offer_install=False)

    assert [listing.plugin_identifier for listing in page] == ["weather"]
    assert [row["offered_version"] for row in StoreListingSerializer(page, many=True).data] == ["1.1.0-beta.1"]


def test_a_stored_version_this_epicstaff_cannot_read_is_skipped(member_client, weather_with_beta):
    listing = MarketListing.objects.get(plugin_identifier="weather")
    listing.entry = {
        **listing.entry,
        "versions": [*listing.entry["versions"], {"channel": "stable"}, {"version": "not-semver"}, "1.9.0"],
    }
    listing.save(update_fields=["entry"])

    response = member_client.get(STORE_URL)

    assert response.status_code == 200, response.content
    assert {row["plugin_identifier"]: row["offered_version"] for row in response.json()["results"]} == {"weather": "1.0.0"}
