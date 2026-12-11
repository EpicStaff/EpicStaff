"""A plugin its market unlisted: gone from the Store, refused for a new install and its images not
fetched, while the copy installed from the source is told it is no longer listed and keeps
receiving updates, by hand and by an automatic update, so a fix still reaches it.

Driven through a really signed market folder whose index the market operator edits, the real sync,
Store, install and approval; only the package bucket, the images' bucket and the market's transport
are replaced.
"""

import pytest

from plugins.models import MarketListing, MarketMedia, MarketSource, Plugin, PluginPackage

from tests.plugins_tests.conftest import mark_running
from tests.plugins_tests.market_helpers import (  # noqa: F401 (fixtures)
    SOURCES_URL,
    STORE_INSTALL_URL,
    add_source,
    install_and_approve,
    market,
    market_key,
    market_server,
    media_store,
    package_path,
    png_image,
    revoke,
    run_sync,
    set_listed,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

PLUGINS_URL = "/api/admin/plugins/"
STORE_URL = "/api/plugin-store/"


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    return add_source(superadmin_client, market_key)


def _synced(source_id):
    run_sync(source_id)
    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"


def _install(client, source_id, version, plugin_identifier="weather"):
    return client.post(
        STORE_INSTALL_URL,
        {"source_id": source_id, "plugin_identifier": plugin_identifier, "version": version},
        format="json",
    )


def _store_ids(client):
    return [row["plugin_identifier"] for row in client.get(STORE_URL).json()["results"]]


def _current_version(identifier="weather"):
    return Plugin.objects.select_related("current_package").get(identifier=identifier).current_package.version


@pytest.fixture
def unlisted_installed(superadmin_client, market, source_id, django_capture_on_commit_callbacks):
    """Weather 1.0.0 installed from the source and running; then the market unlisted it; synced."""
    market.publish("weather", "1.0.0")
    _synced(source_id)
    install_and_approve(superadmin_client, source_id, "1.0.0", django_capture_on_commit_callbacks)
    mark_running(Plugin.objects.get(identifier="weather"))
    market.republish("index", set_listed("weather", False))
    _synced(source_id)
    return source_id


def test_an_unlisted_plugin_leaves_the_store_and_its_page_is_not_found(superadmin_client, unlisted_installed):
    assert _store_ids(superadmin_client) == []
    assert superadmin_client.get(f"{STORE_URL}{unlisted_installed}/weather/").status_code == 404
    assert superadmin_client.get(f"{SOURCES_URL}{unlisted_installed}/").json()["listing_count"] == 0


def test_the_installed_copy_is_told_it_is_no_longer_listed(superadmin_client, unlisted_installed):
    [row] = superadmin_client.get(PLUGINS_URL).json()
    detail = superadmin_client.get(f"{PLUGINS_URL}weather/").json()

    assert (row["market_listed"], detail["market_listed"]) == (False, False)
    assert detail["state"] == "running"


def test_a_newer_version_is_offered_and_installed_as_the_update_of_the_installed_copy(
    superadmin_client, market, unlisted_installed, django_capture_on_commit_callbacks
):
    market.publish("weather", "1.0.2")
    _synced(unlisted_installed)
    assert MarketListing.objects.get().listed is False

    offered = superadmin_client.get(f"{PLUGINS_URL}weather/").json()["market_update"]
    assert (offered["version"], offered["channel"]) == ("1.0.2", "stable")

    install_and_approve(superadmin_client, unlisted_installed, "1.0.2", django_capture_on_commit_callbacks)

    assert _current_version() == "1.0.2"


def test_an_automatic_source_installs_the_update_of_an_unlisted_plugin(
    superadmin_client, market, unlisted_installed, django_capture_on_commit_callbacks
):
    superadmin_client.patch(f"{SOURCES_URL}{unlisted_installed}/", {"update_policy": "automatic"}, format="json")
    market.publish("weather", "1.0.2")

    with django_capture_on_commit_callbacks(execute=True):
        _synced(unlisted_installed)

    assert _current_version() == "1.0.2"


def test_a_new_install_of_an_unlisted_plugin_is_refused_before_any_download(
    superadmin_client, market, source_id, market_server
):
    market.publish("weather", "1.0.0")
    market.republish("index", set_listed("weather", False))
    _synced(source_id)

    response = _install(superadmin_client, source_id, "1.0.0")

    assert response.status_code == 404, response.content
    assert response.json()["errors"][0]["code"] == "market_listing_not_found"
    assert market_server.requested_names.count(package_path("weather", "1.0.0")) == 0
    assert not PluginPackage.objects.exists()


def test_the_images_of_an_unlisted_plugin_are_not_fetched_and_come_back_once_it_is_listed_again(
    superadmin_client, market, source_id, market_server, media_store
):
    market.publish("weather", "1.0.0")
    market.set_listing("weather", icon=png_image("icon"))
    market.republish("index", set_listed("weather", False))
    _synced(source_id)
    icon = market.image_reference("weather")

    assert icon["path"] not in market_server.requested_names
    assert not MarketMedia.objects.exists()

    market.republish("index", set_listed("weather", True))
    _synced(source_id)

    assert icon["path"] in market_server.requested_names
    assert list(MarketMedia.objects.values_list("sha256", flat=True)) == [icon["sha256"]]
    assert _store_ids(superadmin_client) == ["weather"]


@pytest.mark.parametrize(
    "version",
    ["1.1.0-beta.1", "1.0.1", "9.9.9"],
    ids=["a beta the source does not offer", "a revoked version", "a version it never listed"],
)
def test_a_new_install_of_an_unlisted_plugin_is_not_found_whatever_the_version(
    superadmin_client, market, source_id, version
):
    market.publish("weather", "1.0.0")
    market.publish("weather", "1.0.1")
    market.publish("weather", "1.1.0-beta.1", channel="beta")
    market.republish("revocations", revoke("weather", ["1.0.1"]))
    market.republish("index", set_listed("weather", False))
    _synced(source_id)

    response = _install(superadmin_client, source_id, version)

    assert response.status_code == 404, response.content
    assert response.json()["errors"][0]["code"] == "market_listing_not_found"
