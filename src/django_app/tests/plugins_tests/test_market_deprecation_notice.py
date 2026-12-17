"""A market's deprecation of a version: shown on the installed plugin (list and detail) from its bound
source only, skipped by the Store's default install target and by the update offer, while the
deprecated version stays installable by choosing it.

Driven through a really signed market folder whose index the market operator edits, the real sync,
Store, install and approval; only the package bucket and the market's transport are replaced.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from plugins.models import MarketSource, Plugin

from tests.plugins_tests.conftest import mark_running
from tests.plugins_tests.market_helpers import (  # noqa: F401 (fixtures)
    MARKET_NAME,
    STORE_INSTALL_URL,
    SOURCES_URL,
    MarketFolder,
    MarketServer,
    add_source,
    deprecate,
    install_and_approve,
    market,
    market_key,
    market_server,
    revoke,
    run_sync,
    serve_markets,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

PLUGINS_URL = "/api/admin/plugins/"
STORE_URL = "/api/plugin-store/"
MESSAGE = "Use 1.1.0: 1.0.0 drops saved places on upgrade."
OTHER_MARKET_URL = "https://other-market.example/"
OTHER_MARKET_NAME = "Other market"


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    return add_source(superadmin_client, market_key)


def _synced(source_id):
    run_sync(source_id)
    assert MarketSource.objects.get(pk=source_id).sync_status == "ok"


def _notice(client, identifier="weather"):
    """(`market_deprecation`, `market_listed`) as the list and the detail show them; they must agree."""
    [row] = [row for row in client.get(PLUGINS_URL).json() if row["identifier"] == identifier]
    detail = client.get(f"{PLUGINS_URL}{identifier}/").json()
    assert (row["market_deprecation"], row["market_listed"]) == (detail["market_deprecation"], detail["market_listed"])
    return detail["market_deprecation"], detail["market_listed"]


@pytest.fixture
def install(superadmin_client, market, source_id, django_capture_on_commit_callbacks):
    """Factory → `version` of the plugin published, synced, installed from the source, running."""

    def _install(plugin_identifier="weather", version="1.0.0"):
        market.publish(plugin_identifier, version)
        _synced(source_id)
        install_and_approve(superadmin_client, source_id, version, django_capture_on_commit_callbacks, plugin_identifier)
        return mark_running(Plugin.objects.get(identifier=plugin_identifier))

    return _install


# ---- the notice on the installed plugin ----


def test_a_deprecated_running_version_shows_the_market_s_message_on_the_list_and_the_detail(
    superadmin_client, install, market, source_id
):
    install()
    market.republish("index", deprecate("weather", "1.0.0", MESSAGE))
    _synced(source_id)

    deprecation, listed = _notice(superadmin_client)

    assert deprecation == {"version": "1.0.0", "message": MESSAGE, "market_name": MARKET_NAME}
    assert listed is True
    assert Plugin.objects.get(identifier="weather").state == "running"


def test_a_version_the_plugin_does_not_run_is_no_notice(superadmin_client, install, market, source_id):
    install()
    market.publish("weather", "1.1.0")
    market.republish("index", deprecate("weather", "1.1.0", MESSAGE))
    _synced(source_id)

    assert _notice(superadmin_client) == (None, True)


def test_withdrawing_the_deprecation_removes_the_notice(superadmin_client, install, market, source_id):
    install()
    market.republish("index", deprecate("weather", "1.0.0", MESSAGE))
    _synced(source_id)
    market.republish("index", deprecate("weather", "1.0.0", None))
    _synced(source_id)

    assert _notice(superadmin_client) == (None, True)


def test_removing_the_source_removes_the_notice(superadmin_client, install, market, source_id):
    install()
    market.republish("index", deprecate("weather", "1.0.0", MESSAGE))
    _synced(source_id)

    assert superadmin_client.delete(f"{SOURCES_URL}{source_id}/").status_code == 204

    assert _notice(superadmin_client) == (None, None)


def test_a_plugin_installed_from_an_upload_has_no_notice(superadmin_client, running_plugin, market, source_id):
    running_plugin(version="1.0.0")
    market.publish("weather", "1.0.0")
    market.republish("index", deprecate("weather", "1.0.0", MESSAGE))
    _synced(source_id)

    assert _notice(superadmin_client) == (None, None)


def test_another_market_deprecating_the_same_plugin_is_no_notice(
    superadmin_client, install, market_key, market_server, monkeypatch, tmp_path_factory
):
    install()
    other = MarketFolder(tmp_path_factory.mktemp("other-market") / "market", market_key, name=OTHER_MARKET_NAME)
    serve_markets(monkeypatch, market_server, MarketServer(other, base_url=OTHER_MARKET_URL))
    other.publish("weather", "1.0.0")
    other.republish("index", deprecate("weather", "1.0.0", MESSAGE))
    _synced(add_source(superadmin_client, market_key, url=OTHER_MARKET_URL))

    assert _notice(superadmin_client) == (None, True)


def test_the_list_runs_the_same_number_of_queries_for_one_or_three_deprecated_plugins(
    superadmin_client, install, market, source_id
):
    def list_queries():
        with CaptureQueriesContext(connection) as queries:
            rows = superadmin_client.get(PLUGINS_URL).json()
        assert all(row["market_deprecation"]["message"] == MESSAGE for row in rows)
        return len(queries)

    install("weather")
    market.republish("index", deprecate("weather", "1.0.0", MESSAGE))
    _synced(source_id)
    one = list_queries()
    install("radar")
    install("tides")
    market.republish("index", deprecate("radar", "1.0.0", MESSAGE))
    market.republish("index", deprecate("tides", "1.0.0", MESSAGE))
    _synced(source_id)

    assert list_queries() == one


# ---- the Store and the update offer skip a deprecated version ----


@pytest.fixture
def newest_deprecated(market, source_id):
    """Weather 1.0.0 and 1.1.0, the newest deprecated; synced."""
    market.publish("weather", "1.0.0")
    market.publish("weather", "1.1.0")
    market.republish("index", deprecate("weather", "1.1.0", MESSAGE))
    _synced(source_id)
    return source_id


def test_the_default_install_target_skips_a_deprecated_version_which_stays_listed(
    superadmin_client, newest_deprecated
):
    page = superadmin_client.get(f"{STORE_URL}{newest_deprecated}/weather/").json()

    assert (page["installable_version"], page["release"]["version"]) == ("1.0.0", "1.0.0")
    assert [(version["version"], version["deprecated"]) for version in page["versions"]] == [
        ("1.1.0", MESSAGE),
        ("1.0.0", None),
    ]


@pytest.mark.parametrize(
    ("deprecated", "revoked", "offered"),
    [
        ([], [], "1.1.0"),
        (["1.1.0"], [], "1.0.0"),
        ([], ["1.1.0"], "1.0.0"),
        (["1.0.0", "1.1.0"], [], "1.1.0"),
        (["1.0.0"], ["1.1.0"], "1.0.0"),
        ([], ["1.0.0", "1.1.0"], "1.1.0"),
    ],
    ids=["none", "newest deprecated", "newest revoked", "all deprecated", "deprecated or revoked", "all revoked"],
)
def test_the_store_row_offers_the_page_s_default_install_target(
    superadmin_client, market, source_id, deprecated, revoked, offered
):
    market.publish("weather", "1.0.0")
    market.publish("weather", "1.1.0")
    for version in deprecated:
        market.republish("index", deprecate("weather", version, MESSAGE))
    if revoked:
        market.republish("revocations", revoke("weather", revoked))
    _synced(source_id)

    [row] = superadmin_client.get(STORE_URL).json()["results"]
    page = superadmin_client.get(f"{STORE_URL}{source_id}/weather/").json()

    assert (row["offered_version"], row["offered_channel"]) == (offered, "stable")
    assert (page["offered_version"], page["release"]["version"]) == (offered, offered)
    assert row["version"] == "1.1.0"


def test_the_store_list_runs_the_same_number_of_queries_for_one_or_three_rows(
    superadmin_client, market, source_id
):
    def list_queries():
        with CaptureQueriesContext(connection) as queries:
            rows = superadmin_client.get(STORE_URL).json()["results"]
        assert all(row["offered_version"] == "1.0.0" for row in rows)
        return len(queries)

    market.publish("weather", "1.0.0")
    market.publish("weather", "1.1.0")
    market.republish("index", deprecate("weather", "1.1.0", MESSAGE))
    _synced(source_id)
    one = list_queries()
    for plugin in ("radar", "tides"):
        market.publish(plugin, "1.0.0")
    _synced(source_id)

    assert list_queries() == one


def test_with_every_version_deprecated_the_newest_is_the_default_install_target(
    superadmin_client, market, newest_deprecated
):
    market.republish("index", deprecate("weather", "1.0.0", MESSAGE))
    _synced(newest_deprecated)

    page = superadmin_client.get(f"{STORE_URL}{newest_deprecated}/weather/").json()

    assert page["installable_version"] == "1.1.0"


def test_a_deprecated_version_is_still_installed_when_chosen(superadmin_client, newest_deprecated):
    response = superadmin_client.post(
        STORE_INSTALL_URL,
        {"source_id": newest_deprecated, "plugin_identifier": "weather", "version": "1.1.0"},
        format="json",
    )

    assert response.status_code == 201, response.content
    assert response.json()["version"] == "1.1.0"


def test_the_update_offer_skips_a_deprecated_version(superadmin_client, install, market, source_id):
    install()
    market.publish("weather", "1.0.1")
    market.publish("weather", "1.1.0")
    market.republish("index", deprecate("weather", "1.1.0", MESSAGE))
    _synced(source_id)

    assert superadmin_client.get(f"{PLUGINS_URL}weather/").json()["market_update"]["version"] == "1.0.1"

    market.republish("index", deprecate("weather", "1.0.1", MESSAGE))
    _synced(source_id)

    assert superadmin_client.get(f"{PLUGINS_URL}weather/").json()["market_update"] is None
