"""Updating a plugin from the market source it is bound to: which version is offered, and the update
running through the Store install and the upgrade review, from the bound source with its keys only."""

import json
from datetime import datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from epicstaff_plugin.contracts.market import IndexPlugin
from epicstaff_plugin.signing import generate_secret_key
from plugins.market.market_updates import MarketUpdate, market_update_of, newest_update
from plugins.models import (
    GrantState,
    MarketListing,
    MarketSource,
    MarketSourceKey,
    Plugin,
    PluginPackage,
    PluginState,
    PluginUpgrade,
    ReviewState,
)
from plugins.exceptions import PluginBoundToMarketError, PluginIdentifierTakenError
from plugins.packages.package_provenance import MarketOrigin, PackageProvenance

from tests.plugins_tests.conftest import mark_running
from tests.plugins_tests.market_helpers import (  # noqa: F401 (fixtures)
    run_sync,
    MARKET_NAME,
    MARKET_URL,
    market,
    market_key,
    market_server,
    package_path,
    revoke,
)
from tests.plugins_tests.package_builder import GEOCODING_HOST, backend_manifest, build_package, sample_manifest
from tests.plugins_tests.upgrade_fixtures import active_grant

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
INSTALL_URL = "/api/admin/plugin-store/install/"
PACKAGES_URL = "/api/admin/plugins/packages/"
PLUGINS_URL = "/api/admin/plugins/"
OTHER_URL = "https://other.example/"


def _add_source(client, market_key, url=MARKET_URL):
    response = client.post(SOURCES_URL, {"url": url, "public_key": market_key.public_key.to_text()}, format="json")
    assert response.status_code == 201, response.content
    return response.json()["id"]


def _sync(client, source_id):
    run_sync(source_id)
    response = client.get(f"{SOURCES_URL}{source_id}/")
    assert response.status_code == 200
    assert response.json()["sync"]["status"] == "ok", response.json()["sync"]


def _install(client, source_id, version, plugin_identifier="weather"):
    return client.post(
        INSTALL_URL,
        {"source_id": source_id, "plugin_identifier": plugin_identifier, "version": version},
        format="json",
    )


def _approve(client, package_id, **body):
    return client.post(f"{PACKAGES_URL}{package_id}/approve/", body, format="json")


def _install_and_approve(client, source_id, version, capture, plugin_identifier="weather"):
    review = _install(client, source_id, version, plugin_identifier)
    assert review.status_code == 201, review.content
    with capture(execute=True):
        response = _approve(
            client,
            review.json()["id"],
            reviewed_against_package_id=_current_package_id(plugin_identifier),
            access_growth_acknowledged=True,
        )
    assert response.status_code in (200, 202), response.content
    return response.json()


def _current_package_id(plugin_identifier="weather"):
    return Plugin.objects.filter(identifier=plugin_identifier).values_list("current_package_id", flat=True).first()


def _offered(client, plugin_identifier="weather"):
    """`market_update` as the SuperAdmin's list and the plugin's detail show it; they must agree."""
    [listed] = [row for row in client.get(PLUGINS_URL).json() if row["identifier"] == plugin_identifier]
    detail = client.get(f"{PLUGINS_URL}{plugin_identifier}/").json()
    assert listed["market_update"] == detail["market_update"]
    return detail["market_update"]


def _released_at(market, version, plugin_identifier="weather"):
    index = json.loads(market.read("index.json"))
    plugin = next(plugin for plugin in index["plugins"] if plugin["id"] == plugin_identifier)
    return next(entry["released_at"] for entry in plugin["versions"] if entry["version"] == version)


def _same_instant(left: str, right: str) -> bool:
    return datetime.fromisoformat(left.replace("Z", "+00:00")) == datetime.fromisoformat(right.replace("Z", "+00:00"))


def _package_requests(market_server, version):
    return market_server.requested_names.count(package_path("weather", version))


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    return _add_source(superadmin_client, market_key)


@pytest.fixture
def weather_installed(superadmin_client, market, source_id, django_capture_on_commit_callbacks):
    """Weather 0.1.0 installed from the market source and running; the source's id."""
    market.publish("weather", "0.1.0")
    _sync(superadmin_client, source_id)
    _install_and_approve(superadmin_client, source_id, "0.1.0", django_capture_on_commit_callbacks)
    return source_id


def _publish_and_sync(client, market, source_id, *versions, **options):
    for version in versions:
        market.publish("weather", version, **options)
    _sync(client, source_id)


def _other_source_listing(version):
    """A second source listing weather at `version`, the entry otherwise the bound source's."""
    other = MarketSource.objects.create(base_url=OTHER_URL, name="Other market", market_document={"name": "Other market"})
    entry = MarketListing.objects.get(plugin_identifier="weather").entry
    entry["versions"] = [{**entry["versions"][0], "version": version}]
    MarketListing.objects.create(
        source=other,
        plugin_identifier="weather",
        name="Weather",
        summary=entry["summary"],
        latest_stable_version=version,
        entry=entry,
        synced_at=timezone.now(),
    )
    return other


# ---- which version is offered ----


def test_a_newer_stable_version_of_the_bound_source_is_offered_on_the_list_and_the_detail(
    superadmin_client, weather_installed, market
):
    assert _offered(superadmin_client) is None

    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")

    offered = _offered(superadmin_client)
    assert (offered["version"], offered["index_expired"]) == ("0.2.0", False)
    assert _same_instant(offered["released_at"], _released_at(market, "0.2.0"))


def test_the_highest_newer_version_is_offered(superadmin_client, weather_installed, market):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.3.0", "0.2.0")

    assert _offered(superadmin_client)["version"] == "0.3.0"


def test_a_plugin_installed_from_an_upload_is_offered_nothing(superadmin_client, source_id, market, running_plugin):
    running_plugin()
    _publish_and_sync(superadmin_client, market, source_id, "0.2.0")

    assert _offered(superadmin_client) is None


def test_an_uninstalled_plugin_is_offered_nothing(superadmin_client, weather_installed, market):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")
    Plugin.objects.update(state=PluginState.UNINSTALLING)

    assert _offered(superadmin_client) is None


def test_another_source_s_higher_version_is_never_offered_nor_installed(
    superadmin_client, weather_installed, market_server
):
    other = _other_source_listing("9.0.0")

    assert _offered(superadmin_client) is None

    response = _install(superadmin_client, other.pk, "9.0.0")

    assert response.status_code == 409
    assert response.json()["code"] == "plugin_identifier_taken"
    assert f"it is installed from the market source {MARKET_NAME}" in response.json()["message"]
    assert not [name for name in market_server.requested_names if name.endswith(".esplugin") and "9.0.0" in name]
    assert not any(str(request.url).startswith(OTHER_URL) for request in market_server.requests)
    assert list(PluginPackage.objects.values_list("version", flat=True)) == ["0.1.0"]


def test_a_beta_version_is_not_offered(superadmin_client, weather_installed, market):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0", channel="beta")

    assert _offered(superadmin_client) is None


def test_an_unlisted_plugin_is_offered_nothing(superadmin_client, weather_installed, market):
    market.publish("weather", "0.2.0")
    market.republish("index", lambda index: index["plugins"][0].update(listed=False))
    _sync(superadmin_client, weather_installed)

    assert _offered(superadmin_client) is None


def test_a_version_that_differs_only_in_build_metadata_is_not_offered(superadmin_client, weather_installed, market):
    def rebuild(index):
        index["plugins"][0]["versions"][0]["version"] = "0.1.0+2"

    market.republish("index", rebuild)
    _sync(superadmin_client, weather_installed)

    assert MarketListing.objects.get().latest_stable_version == "0.1.0+2"
    assert _offered(superadmin_client) is None


@pytest.mark.parametrize(
    ("revoked", "expected"),
    [(["0.3.0"], "0.2.0"), (["0.2.0", "0.3.0"], None), ("*", None)],
    ids=["the newest", "every newer one", "every version"],
)
def test_a_revoked_version_is_never_offered(superadmin_client, weather_installed, market, revoked, expected):
    market.publish("weather", "0.2.0")
    market.publish("weather", "0.3.0")
    market.republish("revocations", revoke("weather", revoked))
    _sync(superadmin_client, weather_installed)

    offered = _offered(superadmin_client)

    assert (offered["version"] if offered else None) == expected


def test_an_expired_index_still_offers_the_update_marked_expired_and_the_install_refuses_it(
    superadmin_client, weather_installed, market, market_server
):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")
    MarketSource.objects.update(index_expires_at=timezone.now() - timedelta(seconds=1))

    offered = _offered(superadmin_client)
    response = _install(superadmin_client, weather_installed, "0.2.0")

    assert (offered["version"], offered["index_expired"]) == ("0.2.0", True)
    assert (response.status_code, response.json()["code"]) == (409, "market_index_expired")
    assert _package_requests(market_server, "0.2.0") == 0


def test_an_update_must_be_newer_than_the_open_upgrade_s_target(
    superadmin_client, source_id, market, plugin_node, django_capture_on_commit_callbacks
):
    market.publish(manifest=backend_manifest(version="0.1.0"))
    _sync(superadmin_client, source_id)
    _install_and_approve(superadmin_client, source_id, "0.1.0", django_capture_on_commit_callbacks)
    mark_running(Plugin.objects.select_related("current_package").get())
    market.publish(manifest=backend_manifest(version="0.3.0"))
    _sync(superadmin_client, source_id)
    upgrading = _install_and_approve(superadmin_client, source_id, "0.3.0", django_capture_on_commit_callbacks)
    assert (upgrading["current_version"], upgrading["upgrade"]["to_version"]) == ("0.1.0", "0.3.0")
    market.publish(manifest=backend_manifest(version="0.2.0"))
    _sync(superadmin_client, source_id)

    assert _offered(superadmin_client) is None
    response = _install(superadmin_client, source_id, "0.2.0")
    assert (response.status_code, response.json()["code"]) == (409, "plugin_version_not_newer")
    assert response.json()["latest_version"] == "0.3.0"

    market.publish(manifest=backend_manifest(version="0.4.0"))
    _sync(superadmin_client, source_id)

    assert _offered(superadmin_client)["version"] == "0.4.0"


def test_a_plugin_whose_source_was_removed_is_offered_nothing_even_when_the_url_is_added_again(
    superadmin_client, weather_installed, market, market_key, market_server
):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")
    assert superadmin_client.delete(f"{SOURCES_URL}{weather_installed}/").status_code == 204
    assert _offered(superadmin_client) is None

    readded = _add_source(superadmin_client, market_key)
    _sync(superadmin_client, readded)
    response = _install(superadmin_client, readded, "0.2.0")

    assert _offered(superadmin_client) is None
    assert response.status_code == 409
    assert response.json()["code"] == "plugin_identifier_taken"
    assert f"it is installed from the removed market source {MARKET_URL}" in response.json()["message"]
    assert _package_requests(market_server, "0.2.0") == 0


# ---- the version an update must be newer than ----


@pytest.mark.parametrize("version", ["0.1.0", "0.1.0+2"], ids=["the installed version", "with build metadata"])
def test_an_install_of_a_version_that_is_not_newer_is_refused_before_downloading(
    superadmin_client, weather_installed, market_server, version
):
    downloads_before = _package_requests(market_server, "0.1.0")

    response = _install(superadmin_client, weather_installed, version)

    assert response.status_code == 409
    assert response.json() == {
        "status_code": 409,
        "code": "plugin_version_not_newer",
        "message": "0.1.0 is not newer than the installed 0.1.0",
        "installed_version": "0.1.0",
        "latest_version": "0.1.0",
    }
    assert _package_requests(market_server, "0.1.0") == downloads_before
    assert list(PluginPackage.objects.values_list("version", flat=True)) == ["0.1.0"]


# ---- installing the update ----


def test_the_update_goes_through_the_upgrade_review_and_its_access_growth(
    superadmin_client, source_id, market, plugin_node, django_capture_on_commit_callbacks
):
    market.publish(manifest=backend_manifest(version="0.1.0"))
    _sync(superadmin_client, source_id)
    _install_and_approve(superadmin_client, source_id, "0.1.0", django_capture_on_commit_callbacks)
    mark_running(Plugin.objects.select_related("current_package").get())
    market.publish(manifest=backend_manifest(version="0.2.0", outbound_hosts=[dict(GEOCODING_HOST)]))
    _sync(superadmin_client, source_id)

    installed = _install(superadmin_client, source_id, "0.2.0")
    review = installed.json()
    refused = _approve(superadmin_client, review["id"], reviewed_against_package_id=_current_package_id())
    with django_capture_on_commit_callbacks(execute=True):
        started = _approve(
            superadmin_client,
            review["id"],
            reviewed_against_package_id=_current_package_id(),
            access_growth_acknowledged=True,
        )

    assert installed.status_code == 201
    assert (review["is_upgrade"], review["current_version"]) == (True, "0.1.0")
    assert review["access_growth"]["requires_acknowledgement"] is True
    assert review["access_growth"]["outbound_hosts"] == [GEOCODING_HOST]
    assert (refused.status_code, refused.json()["code"]) == (400, "access_growth_not_acknowledged")
    assert started.status_code == 202, started.content
    assert started.json()["open_upgrade"]["from_version"] == "0.1.0"
    assert started.json()["upgrade"]["to_version"] == "0.2.0"


def test_after_the_update_every_organization_is_on_the_new_version_and_the_binding_is_unchanged(
    superadmin_client, superadmin, weather_installed, market, acme, beta, django_capture_on_commit_callbacks
):
    plugin = Plugin.objects.select_related("current_package").get()
    grants = [active_grant(plugin, acme, superadmin), active_grant(plugin, beta, superadmin)]
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")

    detail = _install_and_approve(superadmin_client, weather_installed, "0.2.0", django_capture_on_commit_callbacks)

    assert (detail["current_version"], detail["open_upgrade"], detail["market_update"]) == ("0.2.0", None, None)
    assert detail["market_source"] == {"id": weather_installed, "name": MARKET_NAME, "url": MARKET_URL}
    for grant in grants:
        grant.refresh_from_db()
        assert (grant.state, grant.installed_version) == (GrantState.ACTIVE, "0.2.0")
    plugin.refresh_from_db()
    assert (plugin.market_source_id, plugin.market_source_url) == (weather_installed, MARKET_URL)
    assert plugin.current_package.market_source_id == weather_installed


@pytest.mark.parametrize("signer", ["a key the source does not pin", "a key the deployment trusts"])
def test_an_update_not_signed_with_the_bound_source_s_key_is_untrusted(
    superadmin_client, weather_installed, market, trusts_release_key, signer
):
    key = generate_secret_key() if signer == "a key the source does not pin" else trusts_release_key
    market.publish("weather", "0.2.0")
    market.replace_package(
        build_package(manifest=sample_manifest(version="0.2.0"), signed_with=key), version="0.2.0"
    )
    _sync(superadmin_client, weather_installed)

    response = _install(superadmin_client, weather_installed, "0.2.0")

    assert response.status_code == 502
    assert response.json()["code"] == "market_package_untrusted"
    assert list(PluginPackage.objects.values_list("version", flat=True)) == ["0.1.0"]


def test_an_update_revoked_before_the_install_is_refused(superadmin_client, weather_installed, market, market_server):
    market.publish("weather", "0.2.0")
    market.republish("revocations", revoke("weather", ["0.2.0"]))
    _sync(superadmin_client, weather_installed)

    response = _install(superadmin_client, weather_installed, "0.2.0")

    assert (response.status_code, response.json()["code"]) == (409, "market_release_revoked")
    assert _package_requests(market_server, "0.2.0") == 0


def test_an_update_revoked_after_the_download_cannot_be_approved(superadmin_client, weather_installed, market):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")
    review = _install(superadmin_client, weather_installed, "0.2.0").json()
    market.republish("revocations", revoke("weather", ["0.2.0"]))
    _sync(superadmin_client, weather_installed)

    response = _approve(superadmin_client, review["id"], reviewed_against_package_id=_current_package_id())

    assert (response.status_code, response.json()["code"]) == (409, "market_release_revoked")
    assert Plugin.objects.get().current_package.version == "0.1.0"
    assert not PluginUpgrade.objects.exists()


def test_an_update_whose_source_was_removed_before_approval_cannot_be_approved(
    superadmin_client, weather_installed, market
):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")
    review = _install(superadmin_client, weather_installed, "0.2.0").json()
    assert superadmin_client.delete(f"{SOURCES_URL}{weather_installed}/").status_code == 204

    response = _approve(superadmin_client, review["id"], reviewed_against_package_id=_current_package_id())

    assert (response.status_code, response.json()["code"]) == (409, "market_source_removed")
    assert Plugin.objects.get().current_package.version == "0.1.0"
    assert not PluginUpgrade.objects.exists()


def test_a_pending_update_moved_to_another_source_is_refused_at_approval_even_with_the_same_key(
    superadmin_client, weather_installed, market, market_key
):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")
    review = _install(superadmin_client, weather_installed, "0.2.0").json()
    other = MarketSource.objects.create(base_url=OTHER_URL, name="Other market", market_document={"name": "Other market"})
    MarketSourceKey.objects.create(
        source=other,
        key_id=market_key.public_key.display_id,
        public_key=market_key.public_key.to_text(),
        pinned_at=timezone.now(),
    )
    PluginPackage.objects.filter(pk=review["id"]).update(market_source=other, market_source_url=OTHER_URL)

    response = _approve(
        superadmin_client, review["id"], reviewed_against_package_id=_current_package_id(), access_growth_acknowledged=True
    )

    assert response.status_code == 409
    assert response.json()["code"] == "plugin_identifier_taken"
    assert f"it is installed from the market source {MARKET_NAME}" in response.json()["message"]
    plugin = Plugin.objects.select_related("current_package").get()
    assert (plugin.current_package.version, plugin.market_source_id) == ("0.1.0", weather_installed)
    assert PluginPackage.objects.get(pk=review["id"]).review_state == ReviewState.PENDING
    assert not PluginUpgrade.objects.exists()


def test_a_source_removed_while_the_offer_is_computed_offers_nothing(superadmin_client, weather_installed, market):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")
    plugin = Plugin.objects.select_related("current_package").get()
    removed = []

    def remove_the_source_before_it_is_read(execute, sql, params, many, context):
        if not removed and f'FROM "{MarketSource._meta.db_table}"' in sql:
            removed.append(sql)
            # Removed as the source service's delete removes it: its keys and listings go, the
            # plugin's and its packages' binding is cleared.
            MarketSource.objects.filter(pk=weather_installed).delete()
        return execute(sql, params, many, context)

    with connection.execute_wrapper(remove_the_source_before_it_is_read):
        update = market_update_of(plugin)

    assert removed and update is None


# ---- the list's query count ----


def test_the_list_runs_the_same_number_of_queries_for_one_or_three_plugins_with_updates(
    superadmin_client, source_id, market, django_capture_on_commit_callbacks
):
    def install_with_update(plugin_identifier):
        market.publish(plugin_identifier, "0.1.0")
        _sync(superadmin_client, source_id)
        _install_and_approve(
            superadmin_client, source_id, "0.1.0", django_capture_on_commit_callbacks, plugin_identifier
        )
        market.publish(plugin_identifier, "0.2.0")
        _sync(superadmin_client, source_id)

    def list_queries():
        with CaptureQueriesContext(connection) as queries:
            rows = superadmin_client.get(PLUGINS_URL).json()
        assert all(row["market_update"]["version"] == "0.2.0" for row in rows)
        return len(queries)

    install_with_update("weather")
    one = list_queries()
    install_with_update("radar")
    install_with_update("tides")

    assert list_queries() == one


# ---- the rule itself ----


@pytest.fixture
def two_versions(market):
    """Weather's index entry listing 0.1.0 and 0.2.0, both stable."""
    market.publish("weather", "0.1.0")
    market.publish("weather", "0.2.0")
    [entry] = json.loads(market.read("index.json"))["plugins"]
    return IndexPlugin.model_validate(entry)


NOW = timezone.now()


@pytest.mark.parametrize(
    ("expires_at", "expired"),
    [(None, False), (NOW + timedelta(microseconds=1), False), (NOW, True), (NOW - timedelta(days=1), True)],
    ids=["no expiry", "just before", "at the instant", "long past"],
)
def test_an_index_counts_as_expired_from_its_expiry_instant_on(two_versions, expires_at, expired):
    update = newest_update(two_versions, MarketSource(revocations=[], index_expires_at=expires_at), "0.1.0", NOW)

    assert update == MarketUpdate(
        version="0.2.0", released_at=two_versions.versions[1].released_at, index_expired=expired
    )


@pytest.mark.parametrize(
    ("latest_approved", "expected"),
    [("0.1.0", "0.2.0"), ("0.2.0-rc.1", "0.2.0"), ("0.2.0", None), ("0.2.0+9", None), ("1.0.0", None)],
)
def test_only_a_version_newer_than_the_latest_approved_one_is_offered(two_versions, latest_approved, expected):
    update = newest_update(two_versions, MarketSource(revocations=[]), latest_approved, NOW)

    assert (update.version if update else None) == expected


def test_an_unreadable_stored_listing_offers_nothing(superadmin_client, weather_installed, market):
    _publish_and_sync(superadmin_client, market, weather_installed, "0.2.0")
    listing = MarketListing.objects.get()
    listing.entry = {**listing.entry, "versions": []}
    listing.save(update_fields=["entry"])

    assert _offered(superadmin_client) is None


SOURCE_A = MarketSource(pk=1, name="Market A", base_url="https://a.example/")
SOURCE_B = MarketSource(pk=2, name="Market B", base_url="https://b.example/")


def _from(source: MarketSource | None) -> PackageProvenance:
    if source is None:
        return PackageProvenance(MarketOrigin(source_id=None, source_name=None, source_url="https://a.example/", pinned_keys=()))
    return PackageProvenance(
        MarketOrigin(source_id=source.pk, source_name=source.name, source_url=source.base_url, pinned_keys=())
    )


def _plugin(bound_to: MarketSource | None, *, installed=True, source_removed=False) -> Plugin:
    plugin = Plugin(identifier="weather", name="Weather", current_package_id=7 if installed else None)
    if source_removed:
        plugin.market_source_url = "https://a.example/"
    elif bound_to is not None:
        plugin.market_source = bound_to
        plugin.market_source_url = bound_to.base_url
    return plugin


@pytest.mark.parametrize(
    ("provenance", "plugin", "refusal"),
    [
        (_from(SOURCE_A), _plugin(SOURCE_A), None),
        (_from(SOURCE_A), _plugin(SOURCE_A, installed=False), None),
        (_from(SOURCE_B), _plugin(SOURCE_A), PluginIdentifierTakenError),
        (_from(SOURCE_A), _plugin(None), PluginIdentifierTakenError),
        (_from(SOURCE_A), _plugin(None, source_removed=True), PluginIdentifierTakenError),
        (_from(None), _plugin(None, source_removed=True), PluginIdentifierTakenError),
        (PackageProvenance.uploaded(), _plugin(SOURCE_A), PluginBoundToMarketError),
        (PackageProvenance.uploaded(), _plugin(None, source_removed=True), PluginBoundToMarketError),
        (PackageProvenance.uploaded(), _plugin(None), None),
    ],
    ids=[
        "an update from the bound source",
        "a first install",
        "another source",
        "a plugin installed from an upload",
        "a re-added source of a plugin whose source was removed",
        "a package whose source was removed too",
        "an upload of a bound plugin",
        "an upload of a plugin whose source was removed",
        "an upload of an uploaded plugin",
    ],
)
def test_only_the_bound_source_may_bring_a_new_package_of_an_installed_plugin(provenance, plugin, refusal):
    if refusal is None:
        provenance.check_may_register(plugin, None)
    else:
        with pytest.raises(refusal):
            provenance.check_may_register(plugin, None)
