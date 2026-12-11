"""The same plugin id in two market sources: both are listed, each with its source; it installs
from one only, the other listing says why it cannot, updates come only from the source it is
bound to, and the organization's actions live on that source's listing."""

import pytest
from plugins.models import MarketSource, Plugin, PluginGrant

from tests.plugins_tests.conftest import mark_running
from tests.plugins_tests.market_helpers import (  # noqa: F401 (fixtures)
    MARKET_NAME,
    MARKET_URL,
    PACKAGES_URL,
    SOURCES_URL,
    STORE_INSTALL_URL,
    MarketFolder,
    MarketServer,
    add_source,
    install_and_approve,
    market,
    market_key,
    market_server,
    run_sync,
    serve_markets,
)
from tests.plugins_tests.package_builder import sample_manifest

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

STORE_URL = "/api/plugin-store/"
OTHER_MARKET_URL = "https://other-market.example/"
OTHER_MARKET_NAME = "Other market"


def _page_url(source_id, plugin_identifier="weather"):
    return f"/api/plugin-store/{source_id}/{plugin_identifier}/"


def _in_org(client, organization):
    client.credentials(HTTP_X_ORGANIZATION_ID=str(organization.pk))
    return client


@pytest.fixture
def other_market(tmp_path_factory, market_key, market_server, monkeypatch):
    """A second market at another address, served next to `market`; signed with the same key."""
    folder = MarketFolder(tmp_path_factory.mktemp("other-market") / "market", market_key, name=OTHER_MARKET_NAME)
    serve_markets(monkeypatch, market_server, MarketServer(folder, base_url=OTHER_MARKET_URL))
    return folder


@pytest.fixture
def two_sources(superadmin_client, market, other_market, market_key):
    """Weather 0.1.0 listed by both markets, both added and synced: (A, B)."""
    market.publish("weather", "0.1.0")
    other_market.publish("weather", "0.1.0")
    first = add_source(superadmin_client, market_key)
    second = add_source(superadmin_client, market_key, OTHER_MARKET_URL)
    run_sync(first)
    run_sync(second)
    return first, second


@pytest.fixture
def installed_from_first(superadmin_client, two_sources, django_capture_on_commit_callbacks):
    first, _ = two_sources
    install_and_approve(superadmin_client, first, "0.1.0", django_capture_on_commit_callbacks)
    return mark_running(Plugin.objects.select_related("current_package").get(identifier="weather"))


@pytest.fixture
def superadmin_browser(client_as, superadmin):
    return client_as(superadmin)


def _rows(client, **query):
    response = client.get(STORE_URL, query)
    assert response.status_code == 200, response.content
    return {row["source"]["id"]: row for row in response.json()["results"]}


def test_both_sources_list_the_plugin_each_with_its_source(client_as, member_only, acme, two_sources):
    first, second = two_sources
    client = _in_org(client_as(member_only), acme)

    rows = _rows(client)

    assert {source: row["source"]["name"] for source, row in rows.items()} == {
        first: MARKET_NAME,
        second: OTHER_MARKET_NAME,
    }
    assert list(_rows(client, source=first)) == [first]
    assert list(_rows(client, source=second)) == [second]


def test_the_other_source_s_listing_says_the_plugin_is_installed_from_the_first(
    superadmin_browser, two_sources, installed_from_first
):
    first, second = two_sources

    rows = _rows(superadmin_browser)
    page = superadmin_browser.get(_page_url(second)).json()

    expected = {
        "code": "installed_from_other_source",
        "source": {"id": first, "name": MARKET_NAME},
        "source_url": MARKET_URL,
    }
    assert rows[second]["install_blocker"] == expected
    assert page["install_blocker"] == expected
    assert rows[first]["install_blocker"] is None
    assert superadmin_browser.get(_page_url(first)).json()["install_blocker"] is None


def test_installing_from_the_other_source_is_still_refused_with_the_same_message(
    superadmin_client, two_sources, installed_from_first
):
    _, second = two_sources

    response = superadmin_client.post(
        STORE_INSTALL_URL, {"source_id": second, "plugin_identifier": "weather", "version": "0.1.0"}, format="json"
    )

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "plugin_identifier_taken")
    assert response.json()["errors"][0]["detail"] == (
        f"The plugin identifier 'weather' is taken: it is installed from the market source {MARKET_NAME}."
    )


def test_a_package_from_the_first_source_waiting_for_review_blocks_the_other(superadmin_client, superadmin_browser, two_sources):
    first, second = two_sources
    waiting = superadmin_client.post(
        STORE_INSTALL_URL, {"source_id": first, "plugin_identifier": "weather", "version": "0.1.0"}, format="json"
    )
    assert waiting.status_code == 201

    rows = _rows(superadmin_browser)

    assert rows[second]["install_blocker"] == {
        "code": "review_pending_from_other_source",
        "source": {"id": first, "name": MARKET_NAME},
        "source_url": MARKET_URL,
    }
    assert rows[first]["install_blocker"] is None


def test_a_plugin_installed_from_an_upload_blocks_every_listing(superadmin_browser, two_sources, running_plugin):
    running_plugin()

    rows = _rows(superadmin_browser)

    assert {row["install_blocker"]["code"] for row in rows.values()} == {"installed_from_upload"}
    assert all(row["install_blocker"]["source"] is None for row in rows.values())
    assert all(row["install_blocker"]["source_url"] is None for row in rows.values())


def test_a_plugin_whose_source_was_removed_blocks_the_other(superadmin_browser, two_sources, installed_from_first):
    first, second = two_sources
    MarketSource.objects.filter(pk=first).delete()

    rows = _rows(superadmin_browser)

    assert list(rows) == [second]
    assert rows[second]["install_blocker"] == {
        "code": "installed_from_removed_source",
        "source": None,
        "source_url": MARKET_URL,
    }


def test_a_package_waiting_from_a_removed_source_keeps_its_address(superadmin_client, superadmin_browser, two_sources):
    first, second = two_sources
    waiting = superadmin_client.post(
        STORE_INSTALL_URL, {"source_id": first, "plugin_identifier": "weather", "version": "0.1.0"}, format="json"
    )
    assert waiting.status_code == 201
    MarketSource.objects.filter(pk=first).delete()

    assert _rows(superadmin_browser)[second]["install_blocker"] == {
        "code": "review_pending_from_other_source",
        "source": None,
        "source_url": MARKET_URL,
    }


def test_a_member_sees_which_source_the_plugin_is_installed_from_on_the_other_listing(
    client_as, member_only, acme, two_sources, installed_from_first
):
    first, second = two_sources
    client = _in_org(client_as(member_only), acme)

    row = _rows(client)[second]
    page = client.get(_page_url(second)).json()

    for installed in (row["installed"], page["installed"]):
        assert (installed["market_source_id"], installed["market_source_name"]) == (first, MARKET_NAME)


@pytest.mark.parametrize("user", ["member_only", "admin_acme"])
def test_nobody_but_a_superadmin_is_told_why_install_is_unavailable(
    request, client_as, acme, two_sources, installed_from_first, user
):
    _, second = two_sources
    client = _in_org(client_as(request.getfixturevalue(user)), acme)

    assert _rows(client)[second]["install_blocker"] is None
    assert client.get(_page_url(second)).json()["install_blocker"] is None


# ---- updates come only from the bound source ----


@pytest.fixture
def newer_everywhere(installed_from_first, market, other_market, two_sources):
    """The plugin bound to the first source at 0.1.0; the first lists 0.2.0, the other 9.0.0."""
    first, second = two_sources
    market.publish("weather", "0.2.0")
    other_market.publish("weather", "9.0.0")
    run_sync(first)
    run_sync(second)
    return first, second


def test_only_the_bound_source_s_page_offers_an_update(superadmin_browser, newer_everywhere):
    first, second = newer_everywhere

    assert superadmin_browser.get(_page_url(first)).json()["update"]["version"] == "0.2.0"
    assert superadmin_browser.get(_page_url(second)).json()["update"] is None


def _set_policy(client, source_id, policy):
    response = client.patch(f"{SOURCES_URL}{source_id}/", {"update_policy": policy}, format="json")
    assert response.status_code == 200, response.content


def test_an_automatic_other_source_with_a_higher_version_leaves_the_plugin_alone(
    superadmin_client, newer_everywhere, django_capture_on_commit_callbacks
):
    first, second = newer_everywhere
    _set_policy(superadmin_client, second, "automatic")

    with django_capture_on_commit_callbacks(execute=True):
        run_sync(second)

    plugin = Plugin.objects.select_related("current_package").get(identifier="weather")
    assert (plugin.current_package.version, plugin.market_source_id) == ("0.1.0", first)
    assert not plugin.packages.filter(version="9.0.0").exists()


def test_an_automatic_bound_source_updates_the_plugin(superadmin_client, newer_everywhere, django_capture_on_commit_callbacks):
    first, _ = newer_everywhere
    _set_policy(superadmin_client, first, "automatic")

    with django_capture_on_commit_callbacks(execute=True):
        run_sync(first)

    assert Plugin.objects.select_related("current_package").get(identifier="weather").current_package.version == "0.2.0"


# ---- the organization's actions live on the bound source's listing ----


def test_only_the_bound_listing_carries_the_organization_s_actions(client_as, admin_acme, acme, two_sources, installed_from_first):
    first, second = two_sources
    client = _in_org(client_as(admin_acme), acme)

    bound = client.get(_page_url(first)).json()
    other = client.get(_page_url(second)).json()
    rows = _rows(client)

    assert (bound["organization_status"], bound["organization"]["actions"]) == ("available", ["add"])
    assert (other["organization_status"], other["organization"]) == ("unavailable", None)
    assert (rows[first]["organization_status"], rows[second]["organization_status"]) == ("available", "unavailable")


def test_adding_is_by_plugin_so_the_grant_is_the_same_whichever_page_the_button_was_on(
    client_as, admin_acme, acme, two_sources, installed_from_first
):
    first, second = two_sources
    client = _in_org(client_as(admin_acme), acme)

    response = client.post("/api/plugins/weather/organization/")

    assert response.status_code == 201, response.content
    assert PluginGrant.objects.get(org=acme).plugin.market_source_id == first
    rows = _rows(client)
    assert (rows[first]["organization_status"], rows[second]["organization_status"]) == ("added", "unavailable")
