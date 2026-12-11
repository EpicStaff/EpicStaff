"""The Store every signed-in person browses: search and filters, what each organization sees of
its own plugins and nothing of another's, who may browse, a plugin's page, and that it all
answers from what the syncs stored while the market is down."""

import hashlib
from datetime import timedelta

import httpx
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from epicstaff_plugin.contracts.market import IndexPlugin
from plugins.identity.plugin_login_tokens import issue_plugin_login_token
from plugins.market.market_updates import update_offered
from plugins.identity.service_account_authentication import PluginServiceAccountAuthentication
from plugins.models import MarketListing, MarketMedia, MarketSource, Plugin, PluginState
from rbac.access.gates import DenyApiKeyAuth
from rbac.identity.authentication import ApiKeyAuthentication, JwtAuthentication
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.test import APIClient

from tests.plugins_tests.market_helpers import (  # noqa: F401
    run_sync,
    INERT_SVG,
    MARKET_NAME,
    MarketFolder,
    MarketServer,
    market,
    market_key,
    jpeg_image,
    market_server,
    media_store,
    png_image,
    revoke,
    serve_markets,
    smtp_relay,
    webp_image,
)
from tests.plugins_tests.package_builder import backend_manifest, sample_manifest
from tests.plugins_tests.view_walker import drf_views

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
INSTALL_URL = "/api/admin/plugin-store/install/"
PACKAGES_URL = "/api/admin/plugins/packages/"
STORE_URL = "/api/plugin-store/"
FACETS_URL = "/api/plugin-store/facets/"
OTHER_MARKET_URL = "https://other-market.example/"
OTHER_MARKET_NAME = "Other market"


def _page_url(source_id, plugin_identifier="weather"):
    return f"/api/plugin-store/{source_id}/{plugin_identifier}/"


def _sync(client, source_id):
    run_sync(source_id)
    response = client.get(f"{SOURCES_URL}{source_id}/")
    assert response.status_code == 200
    assert response.json()["sync"]["status"] == "ok", response.json()["sync"]


def _add_source(client, url, key):
    response = client.post(SOURCES_URL, {"url": url, "public_key": key.public_key.to_text()}, format="json")
    assert response.status_code == 201, response.content
    return response.json()["id"]


def _in_org(client, organization):
    client.credentials(HTTP_X_ORGANIZATION_ID=str(organization.pk))
    return client


def _ids(response):
    assert response.status_code == 200, response.content
    return [row["plugin_identifier"] for row in response.json()["results"]]


@pytest.fixture
def source_id(superadmin_client, market_server, market_key):
    return _add_source(superadmin_client, market_server.base_url, market_key)


@pytest.fixture
def other_market(tmp_path_factory, market_key, market_server, monkeypatch):
    """A second market, at another address, served next to `market`; signed with the same key."""
    folder = MarketFolder(tmp_path_factory.mktemp("other-market") / "market", market_key, name=OTHER_MARKET_NAME)
    serve_markets(monkeypatch, market_server, MarketServer(folder, base_url=OTHER_MARKET_URL))
    return folder


@pytest.fixture
def member_client(client_as, member_only, acme):
    return _in_org(client_as(member_only), acme)


@pytest.fixture
def beta_member_client(client_as, make_member, beta, role_member):
    return _in_org(client_as(make_member(beta, role_member, "member-beta-store@example.com")), beta)


@pytest.fixture
def install_from(superadmin_client, django_capture_on_commit_callbacks):
    """Factory → the plugin installed from a source's listing and approved: running, bound."""

    def _install(source_id, plugin_identifier="weather", version="0.1.0"):
        response = superadmin_client.post(
            INSTALL_URL,
            {"source_id": source_id, "plugin_identifier": plugin_identifier, "version": version},
            format="json",
        )
        assert response.status_code == 201, response.content
        with django_capture_on_commit_callbacks(execute=True):
            approved = superadmin_client.post(f"{PACKAGES_URL}{response.json()['id']}/approve/", {}, format="json")
        assert approved.status_code == 200, approved.content
        return Plugin.objects.get(identifier=plugin_identifier)

    return _install


# ---- search and filters ----


@pytest.fixture
def catalogue(superadmin_client, market, source_id):
    """Four plugins with distinct names, summaries, publishers and categories, synced."""
    market.publish("weather", manifest=sample_manifest(id="weather", name="Weather", publisher={"name": "Open Skies"}))
    market.set_listing("weather", summary="Forecasts for your places.", categories=("forecasts",))
    market.publish("radar", manifest=sample_manifest(id="radar", name="Radar", publisher={"name": "Storm Watch"}))
    market.set_listing("radar", summary="Rain maps.", categories=("forecasts", "maps"))
    market.publish("notes", manifest=sample_manifest(id="notes", name="Notes", publisher={"name": "Paper Co"}))
    market.set_listing("notes", summary="Write 100% of it down_now.", categories=("writing",))
    market.publish("tides", manifest=sample_manifest(id="tides", name="Tide Tables", publisher={"name": "Harbour"}))
    market.set_listing("tides", summary="When the sea comes in.")
    _sync(superadmin_client, source_id)
    return source_id


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        pytest.param("RADAR", ["radar"], id="name, any case"),
        pytest.param("rain MAPS", ["radar"], id="summary"),
        pytest.param("tid", ["tides"], id="plugin id"),
        pytest.param("open skies", ["weather"], id="publisher"),
        pytest.param("100%", ["notes"], id="percent matching itself"),
        pytest.param("0%o", [], id="percent taken literally"),
        pytest.param("o_n", [], id="underscore taken literally"),
        pytest.param("down_now", ["notes"], id="underscore matching itself"),
        pytest.param("", ["notes", "radar", "tides", "weather"], id="empty"),
    ],
)
def test_search_matches_name_summary_id_and_publisher_as_a_literal_substring(member_client, catalogue, query, expected):
    assert _ids(member_client.get(STORE_URL, {"q": query})) == expected


def test_a_query_longer_than_100_characters_is_refused(member_client, catalogue):
    assert member_client.get(STORE_URL, {"q": "a" * 100}).status_code == 200

    response = member_client.get(STORE_URL, {"q": "a" * 101})

    assert response.status_code == 400


def test_the_category_filter_keeps_the_listings_in_it(member_client, catalogue):
    assert _ids(member_client.get(STORE_URL, {"category": "forecasts"})) == ["radar", "weather"]
    assert _ids(member_client.get(STORE_URL, {"category": "maps"})) == ["radar"]
    assert member_client.get(STORE_URL, {"category": "Not A Slug"}).status_code == 400


def test_the_source_filter_keeps_one_source_s_listings(
    superadmin_client, member_client, market, other_market, source_id, market_key
):
    market.publish("weather")
    other_market.publish("radar")
    other_id = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    _sync(superadmin_client, source_id)
    _sync(superadmin_client, other_id)

    assert _ids(member_client.get(STORE_URL, {"source": source_id})) == ["weather"]
    assert _ids(member_client.get(STORE_URL, {"source": other_id})) == ["radar"]
    assert _ids(member_client.get(STORE_URL)) == ["radar", "weather"]


def test_installed_matches_only_the_listing_of_the_source_the_plugin_was_installed_from(
    superadmin_client, member_client, market, other_market, source_id, market_key, install_from, running_plugin
):
    for folder in (market, other_market):
        folder.publish("weather")
        folder.publish("radar", "1.0.0")
    other_id = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    _sync(superadmin_client, source_id)
    _sync(superadmin_client, other_id)
    install_from(source_id, "weather")
    running_plugin(id="radar", version="1.0.0")

    installed = member_client.get(STORE_URL, {"installed": "true"}).json()["results"]
    not_installed = member_client.get(STORE_URL, {"installed": "false"}).json()["results"]

    assert [(row["source"]["id"], row["plugin_identifier"]) for row in installed] == [(source_id, "weather")]
    assert sorted((row["source"]["id"], row["plugin_identifier"]) for row in not_installed) == sorted(
        [(source_id, "radar"), (other_id, "radar"), (other_id, "weather")]
    )
    radar = next(row for row in not_installed if row["source"]["id"] == source_id)
    assert radar["installed"] == {
        "version": "1.0.0",
        "market_source_id": None,
        "market_source_name": None,
        "state": "running",
    }
    weather_elsewhere = next(row for row in not_installed if row["plugin_identifier"] == "weather")
    assert (weather_elsewhere["installed"]["market_source_id"], weather_elsewhere["installed"]["market_source_name"]) == (
        source_id,
        MARKET_NAME,
    )


def test_a_row_says_what_is_installed_from_any_origin_and_nothing_for_a_package_only_waiting(
    superadmin_client, member_client, market, source_id, install_from, running_plugin
):
    for plugin_id in ("weather", "radar", "nightly"):
        market.publish(plugin_id, "1.0.0")
    _sync(superadmin_client, source_id)
    install_from(source_id, "weather", "1.0.0")
    waiting = superadmin_client.post(
        INSTALL_URL, {"source_id": source_id, "plugin_identifier": "radar", "version": "1.0.0"}, format="json"
    )
    assert waiting.status_code == 201
    nightly = running_plugin(id="nightly", version="0.5.0")
    Plugin.objects.filter(pk=nightly.pk).update(state=PluginState.UNINSTALLING)

    installed = {row["plugin_identifier"]: row["installed"] for row in member_client.get(STORE_URL).json()["results"]}

    assert installed == {
        "weather": {
            "version": "1.0.0",
            "market_source_id": source_id,
            "market_source_name": MARKET_NAME,
            "state": "running",
        },
        "radar": None,
        "nightly": {
            "version": "0.5.0",
            "market_source_id": None,
            "market_source_name": None,
            "state": "uninstalling",
        },
    }


def test_a_row_has_the_listing_s_fields_and_the_icon_once_it_is_stored(
    member_client, superadmin_client, market, source_id, media_store
):
    icon = png_image("weather icon")
    market.publish("weather", manifest=sample_manifest(id="weather", publisher={"name": "Open Skies"}))
    market.set_listing("weather", summary="Forecasts.", categories=("forecasts",), icon=icon)
    _sync(superadmin_client, source_id)
    icon_sha256 = MarketListing.objects.get().icon_sha256

    [row] = member_client.get(STORE_URL).json()["results"]

    assert row == {
        "source": {"id": source_id, "name": MARKET_NAME},
        "plugin_identifier": "weather",
        "name": "Weather",
        "summary": "Forecasts.",
        "publisher_name": "Open Skies",
        "categories": ["forecasts"],
        "version": "0.1.0",
        "offered_version": "0.1.0",
        "offered_channel": "stable",
        "icon_url": f"/api/plugin-store/media/{icon_sha256}/",
        "installed": None,
        "organization_status": "unavailable",
        "install_blocker": None,
        "index_expired": False,
    }
    assert APIClient().get(row["icon_url"]).content == icon


def test_an_icon_not_stored_yet_has_no_url(member_client, superadmin_client, market, market_server, source_id, media_store):
    market.publish("weather")
    market.set_listing("weather", icon=png_image("weather icon"))
    market_server.answers[market.image_reference()["path"]] = httpx.Response(404)
    _sync(superadmin_client, source_id)

    [row] = member_client.get(STORE_URL).json()["results"]

    assert row["icon_url"] is None


def test_the_store_pages_with_24_by_default_and_at_most_100(member_client, superadmin_client, market, source_id):
    for number in range(26):
        market.publish(f"plugin{number:02d}", "1.0.0")
    _sync(superadmin_client, source_id)

    first = member_client.get(STORE_URL).json()
    second = member_client.get(STORE_URL, {"page": 2}).json()
    capped = member_client.get(STORE_URL, {"page_size": 500}).json()

    assert first["count"] == 26 and len(first["results"]) == 24 and first["previous"] is None
    assert [row["plugin_identifier"] for row in second["results"]] == ["plugin24", "plugin25"]
    assert second["next"] is None
    assert len(capped["results"]) == 26


def test_the_facets_count_store_listings_per_source_and_category(
    superadmin_client, member_client, market, other_market, source_id, market_key
):
    market.publish("weather")
    market.set_listing("weather", categories=("forecasts",))
    market.publish("radar")
    market.set_listing("radar", categories=("forecasts", "maps"))
    market.publish("hidden")
    market.set_listing("hidden", categories=("secret",))
    market.republish("index", lambda index: next(p for p in index["plugins"] if p["id"] == "hidden").update(listed=False))
    other_market.publish("notes")
    other_id = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    empty_source = MarketSource.objects.create(
        base_url="https://empty.example/", name="Empty market", market_document={"name": "Empty market"}
    )
    _sync(superadmin_client, source_id)
    _sync(superadmin_client, other_id)

    response = member_client.get(FACETS_URL)

    assert response.status_code == 200
    assert response.json() == {
        "sources": [
            {"id": source_id, "name": MARKET_NAME, "listing_count": 2},
            {"id": other_id, "name": OTHER_MARKET_NAME, "listing_count": 1},
        ],
        "categories": [{"slug": "forecasts", "listing_count": 2}, {"slug": "maps", "listing_count": 1}],
    }
    assert empty_source.pk not in [source["id"] for source in response.json()["sources"]]


# ---- what each organization sees ----


@pytest.fixture
def weather_granted_to_beta(superadmin_client, market, source_id, install_from, grant_to, beta):
    """Weather installed from the source and in Beta's Apps list only; the source's id."""
    market.publish("weather")
    _sync(superadmin_client, source_id)
    grant_to(install_from(source_id, "weather"), beta)
    return source_id


def test_a_plugin_another_organization_added_is_available_for_mine(member_client, weather_granted_to_beta):
    [row] = member_client.get(STORE_URL).json()["results"]
    page = member_client.get(_page_url(weather_granted_to_beta)).json()

    assert row["organization_status"] == "available"
    assert page["organization_status"] == "available"
    assert page["organization"]["grant"] is None
    assert _ids(member_client.get(STORE_URL, {"in_my_org": "true"})) == []
    assert _ids(member_client.get(STORE_URL, {"in_my_org": "false"})) == ["weather"]


def test_the_organization_that_added_it_sees_it_added(beta_member_client, weather_granted_to_beta):
    [row] = beta_member_client.get(STORE_URL).json()["results"]

    assert row["organization_status"] == "added"
    assert beta_member_client.get(_page_url(weather_granted_to_beta)).json()["organization_status"] == "added"
    assert _ids(beta_member_client.get(STORE_URL, {"in_my_org": "true"})) == ["weather"]


@pytest.mark.parametrize(
    ("state", "status", "in_my_org"),
    [
        ("granting", "added", False),
        ("install_failed", "added", False),
        ("upgrading", "update_pending", True),
        ("upgrade_failed", "update_pending", False),
        ("suspended", "suspended", False),
        ("purging", "suspended", False),
    ],
)
def test_the_row_and_the_page_say_the_grant_s_status_and_in_my_org_keeps_meaning_the_apps_list(
    beta_member_client, weather_granted_to_beta, state, status, in_my_org
):
    Plugin.objects.get(identifier="weather").grants.update(state=state)

    [row] = beta_member_client.get(STORE_URL).json()["results"]
    page = beta_member_client.get(_page_url(weather_granted_to_beta)).json()

    assert row["organization_status"] == page["organization_status"] == status
    assert page["organization"]["grant"]["state"] == state
    assert _ids(beta_member_client.get(STORE_URL, {"in_my_org": "true"})) == (["weather"] if in_my_org else [])


def test_a_grant_of_the_same_identifier_installed_from_another_source_is_not_added_for_this_listing(
    superadmin_client, beta_member_client, market, other_market, source_id, market_key, install_from, grant_to, beta
):
    market.publish("weather")
    other_market.publish("weather")
    other_id = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    _sync(superadmin_client, source_id)
    _sync(superadmin_client, other_id)
    grant_to(install_from(other_id, "weather"), beta)

    status = {
        row["source"]["id"]: row["organization_status"] for row in beta_member_client.get(STORE_URL).json()["results"]
    }

    assert status == {source_id: "unavailable", other_id: "added"}


@pytest.mark.parametrize("url", [STORE_URL, FACETS_URL, "page"])
def test_naming_an_organization_the_caller_is_not_in_is_refused_with_no_data(
    client_as, member_only, beta, weather_granted_to_beta, url
):
    client = _in_org(client_as(member_only), beta)

    response = client.get(_page_url(weather_granted_to_beta) if url == "page" else url)

    assert response.status_code == 403
    assert set(response.json()) == {"status_code", "code", "message"}


def test_an_unknown_organization_is_not_found_for_a_superadmin(client_as, superadmin, weather_granted_to_beta):
    client = client_as(superadmin)
    client.credentials(HTTP_X_ORGANIZATION_ID="999999")

    response = client.get(STORE_URL)

    assert response.status_code == 404
    assert "results" not in response.json()


@pytest.mark.parametrize("user", ["member_only", "superadmin"])
def test_without_an_organization_the_store_answers_with_no_organization_status(
    request, client_as, weather_granted_to_beta, user
):
    client = client_as(request.getfixturevalue(user))

    [row] = client.get(STORE_URL).json()["results"]
    page = client.get(_page_url(weather_granted_to_beta))
    facets = client.get(FACETS_URL)

    assert row["plugin_identifier"] == "weather"
    assert row["organization_status"] is None
    assert page.status_code == 200
    assert page.json()["organization_status"] is None
    assert page.json()["organization"] is None
    assert facets.status_code == 200


@pytest.mark.parametrize("value", ["true", "false"])
def test_in_my_org_without_an_organization_is_refused(client_as, superadmin, weather_granted_to_beta, value):
    response = client_as(superadmin).get(STORE_URL, {"in_my_org": value})

    assert response.status_code == 400
    assert "X-Organization-Id" in str(response.json())


def test_an_organization_header_that_is_not_an_id_is_refused(client_as, member_only, weather_granted_to_beta):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID="acme")

    response = client.get(STORE_URL)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "org_context_required"


# ---- who may browse ----


@pytest.fixture
def browsable(superadmin_client, market, source_id):
    market.publish("weather")
    _sync(superadmin_client, source_id)
    return source_id


@pytest.mark.parametrize("user", ["viewer_only", "member_only", "admin_acme", "superadmin"])
def test_every_member_and_a_superadmin_who_is_not_one_may_browse(request, client_as, acme, browsable, user):
    client = _in_org(client_as(request.getfixturevalue(user)), acme)

    for url in (STORE_URL, FACETS_URL, _page_url(browsable)):
        assert client.get(url).status_code == 200, url


def test_a_member_signed_in_with_a_token_may_browse(member_only, acme, browsable):
    from rest_framework_simplejwt.tokens import RefreshToken

    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(member_only).access_token}",
        HTTP_X_ORGANIZATION_ID=str(acme.pk),
    )

    assert _ids(client.get(STORE_URL)) == ["weather"]


@pytest.mark.parametrize("url", [STORE_URL, FACETS_URL, "page"])
def test_anonymous_callers_must_log_in(anonymous_client, browsable, url):
    response = anonymous_client.get(_page_url(browsable) if url == "page" else url)

    assert response.status_code == 401
    assert response.json()["errors"][0]["code"] == "not_authenticated"


@pytest.mark.parametrize("key_type", ["user key", "system key"])
def test_api_keys_are_refused(issue_api_key, member_only, acme, browsable, key_type):
    raw_key, _ = issue_api_key(user=member_only, org=acme) if key_type == "user key" else issue_api_key()
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(acme.pk))

    for url in (STORE_URL, FACETS_URL, _page_url(browsable)):
        response = client.get(url)
        assert response.status_code == 403, url
        assert response.json()["errors"][0]["code"] == "permission_denied"


def test_a_plugin_service_account_key_gets_nothing(weather_client, browsable):
    response = weather_client.get(STORE_URL)

    assert response.status_code == 401
    assert "results" not in response.json()


def test_a_plugin_login_token_gets_nothing(member_only, acme, browsable):
    token = issue_plugin_login_token(user=member_only, org_id=acme.pk, grant_id=1, identifier="weather").token
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_X_ORGANIZATION_ID=str(acme.pk))

    assert client.get(STORE_URL).status_code == 401


def test_a_member_may_browse_but_not_install(member_client, browsable):
    response = member_client.post(
        INSTALL_URL, {"source_id": browsable, "plugin_identifier": "weather", "version": "0.1.0"}, format="json"
    )

    assert response.status_code == 403
    assert not Plugin.objects.exists()


def test_every_store_view_but_the_images_is_for_a_person_signed_in_and_reads_no_plugin_credential():
    views = [view for view in drf_views() if view.view_class.__module__ == "plugins.views.plugin_store"]
    routes = {view.route for view in views}

    assert routes == {
        "api/plugin-store/",
        "api/plugin-store/facets/",
        "api/plugin-store/media/<str:sha256>/",
        "api/plugin-store/<int:source_id>/<str:plugin_identifier>/",
    }
    for view in views:
        assert PluginServiceAccountAuthentication not in view.authentication_classes, view.route
        if view.route == "api/plugin-store/media/<str:sha256>/":
            assert view.authentication_classes == ()
            assert view.permission_classes_by_action == {None: (AllowAny,)}
            continue
        assert view.authentication_classes == (JwtAuthentication, ApiKeyAuthentication), view.route
        assert view.permission_classes_by_action == {None: (IsAuthenticated, DenyApiKeyAuth)}, view.route


# ---- while the market is down ----


def test_the_store_answers_from_what_was_synced_while_the_market_is_down(
    superadmin_client, member_client, market, market_server, source_id, media_store
):
    icon = png_image("weather icon")
    market.publish("weather")
    market.set_listing("weather", icon=icon)
    _sync(superadmin_client, source_id)
    market_server.requests.clear()

    def down(request):
        raise httpx.ConnectError("the market is down")

    market_server.handle = down
    list_response = member_client.get(STORE_URL)
    facets = member_client.get(FACETS_URL)
    page = member_client.get(_page_url(source_id))
    image = APIClient().get(list_response.json()["results"][0]["icon_url"])

    assert [list_response.status_code, facets.status_code, page.status_code, image.status_code] == [200] * 4
    assert image.content == icon


# ---- a plugin's page ----


ACCESS = [
    {"resource_type": "flows", "actions": ["read", "create"], "reason": "Creates the forecast flow."},
    {"resource_type": "files", "actions": ["read"], "reason": "Reads the readme."},
]
WILDCARD_HOST = {"host": "*.open-meteo.com", "reason": "Fetches forecasts."}
OPEN_SKIES = {"name": "Open Skies", "url": "https://open-skies.example/"}


@pytest.fixture
def weather_releases(superadmin_client, market, source_id, media_store):
    """Weather 0.1.0, 0.2.0 (with a backend, a database, access and hosts), 0.3.0 beta and
    1.0.0, the last revoked; with a description, a screenshot and links."""
    market.publish("weather", "0.1.0", changelog="First release.")
    market.publish(
        "weather",
        manifest=backend_manifest(
            id="weather",
            version="0.2.0",
            database={},
            access=ACCESS,
            outbound_hosts=[WILDCARD_HOST],
            publisher=OPEN_SKIES,
        ),
        changelog="Adds saved places.",
    )
    market.publish("weather", "0.3.0", channel="beta")
    market.publish("weather", manifest=sample_manifest(id="weather", version="1.0.0", publisher=OPEN_SKIES))
    market.republish("revocations", revoke("weather", ["1.0.0"], reason="Leaks places.", replacement_version="0.2.0"))
    market.set_listing(
        "weather",
        description="# Weather\n\n<script>alert(1)</script> **Forecasts** for [you](javascript:alert(1)).",
        data_disclosure="Stores *place names*.",
        tags=("rain", "sun"),
        homepage="https://open-skies.example/weather",
        support_url="https://open-skies.example/help",
        privacy_policy_url="https://open-skies.example/privacy",
        repository="https://git.example/open-skies/weather",
        screenshots=[(webp_image("map"), "The map"), (webp_image("list"), None)],
    )
    _sync(superadmin_client, source_id)
    return source_id


def test_the_page_shows_the_listing_the_release_it_offers_and_the_stable_versions(member_client, weather_releases):
    response = member_client.get(_page_url(weather_releases))

    assert response.status_code == 200
    page = response.json()
    assert page["source"] == {
        "id": weather_releases,
        "name": MARKET_NAME,
        "homepage": "https://example.com/",
        "index_expired": False,
        "index_expires_at": page["source"]["index_expires_at"],
    }
    assert page["source"]["index_expires_at"] is not None
    assert page["description"] == "# Weather\n\n<script>alert(1)</script> **Forecasts** for [you](javascript:alert(1))."
    assert page["data_disclosure"] == "Stores *place names*."
    assert page["publisher"] == {"name": "Open Skies", "url": "https://open-skies.example/", "git_account": None}
    assert page["publisher_name"] == "Open Skies"
    assert page["tags"] == ["rain", "sun"]
    assert (page["homepage"], page["support_url"], page["privacy_policy_url"], page["repository"]) == (
        "https://open-skies.example/weather",
        "https://open-skies.example/help",
        "https://open-skies.example/privacy",
        "https://git.example/open-skies/weather",
    )
    assert page["version"] == "1.0.0"
    assert page["installable_version"] == "0.2.0"
    assert [
        (version["version"], version["changelog"], version["revoked"]) for version in page["versions"]
    ] == [
        ("1.0.0", None, {"reason": "Leaks places.", "replacement_version": "0.2.0"}),
        ("0.2.0", "Adds saved places.", None),
        ("0.1.0", "First release.", None),
    ]
    assert page["synced_at"] is not None
    assert page["installed"] is None and page["organization_status"] == "unavailable"
    assert page["organization"] is None and page["install_blocker"] is None


def test_the_release_says_in_plain_words_what_installing_it_allows(member_client, weather_releases):
    release = member_client.get(_page_url(weather_releases)).json()["release"]

    assert release["version"] == "0.2.0"
    assert release["revoked"] is False
    assert release["uses_database"] is True
    assert release["user_permissions"] == [
        {"action": "read", "label": "View", "description": "Open Weather and see forecasts."}
    ]
    assert release["access"] == [
        {
            "resource_type": "flows",
            "resource_label": "Flows",
            "actions": [{"code": "read", "label": "View"}, {"code": "create", "label": "Create"}],
            "reason": "Creates the forecast flow.",
        },
        {
            "resource_type": "files",
            "resource_label": "Storage (Files)",
            "actions": [{"code": "read", "label": "View"}],
            "reason": "Reads the readme.",
        },
    ]
    assert release["outbound_hosts"] == [WILDCARD_HOST]
    assert [warning["code"] for warning in release["warnings"]] == [
        "runs_code_in_sandbox",
        "flows_use_missing",
        "wildcard_outbound_host",
    ]
    assert release["deprecated"] is None
    assert set(release) >= {"checks", "review", "build_source", "released_at"}


WEATHER_REPOSITORY = "https://git.example/open-skies/weather"
WEATHER_COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize("visibility", ["private", "public", None])
def test_the_build_source_says_whether_the_repository_is_public_or_private_or_unknown(
    member_client, superadmin_client, market, source_id, visibility
):
    market.publish("weather", repository=WEATHER_REPOSITORY, commit=WEATHER_COMMIT, visibility=visibility)
    _sync(superadmin_client, source_id)
    stored_source = MarketListing.objects.get().entry["versions"][0]["source"]
    # The SDK writes no key at all for an unknown visibility, unlike `tag`, which it writes as null.
    assert ("visibility" in stored_source) is (visibility is not None)

    release = member_client.get(_page_url(source_id)).json()["release"]

    assert release["build_source"] == {
        "repository": WEATHER_REPOSITORY,
        "commit": WEATHER_COMMIT,
        "tag": None,
        "tag_signed_by": None,
        "visibility": visibility,
    }


DECLARED_REPOSITORY = "https://git.example/alice/weather"
DECLARED_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"

# (how the market lists the version, the release's `build`, the release's `build_source`)
BUILD_LISTINGS = {
    "built by the market": (
        {"repository": WEATHER_REPOSITORY, "commit": WEATHER_COMMIT, "built_by": "market"},
        {"by": "market", "declared_source": None},
        WEATHER_COMMIT,
    ),
    "built by the developer, source declared": (
        {"built_by": "developer", "declared_repository": DECLARED_REPOSITORY, "declared_commit": DECLARED_COMMIT},
        {"by": "developer", "declared_source": {"repository": DECLARED_REPOSITORY, "commit": DECLARED_COMMIT}},
        None,
    ),
    "built by the developer, nothing declared": (
        {"built_by": "developer"},
        {"by": "developer", "declared_source": None},
        None,
    ),
    "not stated": ({"repository": WEATHER_REPOSITORY, "commit": WEATHER_COMMIT}, None, WEATHER_COMMIT),
}


@pytest.mark.parametrize(("listing", "build", "built_from_commit"), BUILD_LISTINGS.values(), ids=BUILD_LISTINGS)
def test_the_release_says_who_built_it_and_never_shows_a_declared_source_as_built_from(
    member_client, superadmin_client, market, source_id, listing, build, built_from_commit
):
    market.publish("weather", **listing)
    _sync(superadmin_client, source_id)

    release = member_client.get(_page_url(source_id)).json()["release"]

    assert release["build"] == build
    build_source = release["build_source"]
    assert (build_source["commit"] if build_source else None) == built_from_commit


def test_a_builder_this_epicstaff_does_not_know_is_read_as_not_stated(
    member_client, superadmin_client, market, source_id
):
    market.publish("weather", built_by="developer")

    def a_later_builder(index):
        index["plugins"][0]["versions"][0]["build"] = {"by": "a-later-builder"}

    market.republish("index", a_later_builder)
    _sync(superadmin_client, source_id)
    # The sync stores the index as this EpicStaff reads it.
    assert MarketListing.objects.get().entry["versions"][0]["build"] is None

    release = member_client.get(_page_url(source_id)).json()["release"]

    assert (release["version"], release["build"]) == ("0.1.0", None)


def test_the_page_shows_only_the_screenshots_that_are_stored_in_the_market_s_order(
    member_client, weather_releases, market
):
    first, second = (market.image_reference("weather", "screenshot", position) for position in (0, 1))
    MarketMedia.objects.filter(sha256=second["sha256"]).delete()

    screenshots = member_client.get(_page_url(weather_releases)).json()["screenshots"]

    assert screenshots == [{"url": f"/api/plugin-store/media/{first['sha256']}/", "caption": "The map"}]


def test_when_every_stable_version_is_revoked_nothing_is_installable(
    superadmin_client, member_client, weather_releases, market
):
    market.republish("revocations", revoke("weather", "*"))
    _sync(superadmin_client, weather_releases)

    page = member_client.get(_page_url(weather_releases)).json()

    assert page["installable_version"] is None
    assert (page["release"]["version"], page["release"]["revoked"]) == ("1.0.0", True)
    assert all(version["revoked"] is not None for version in page["versions"])


def test_the_page_shows_where_the_plugin_is_installed_from(member_client, weather_releases, install_from):
    install_from(weather_releases, "weather", "0.1.0")

    page = member_client.get(_page_url(weather_releases)).json()

    assert page["installed"] == {
        "version": "0.1.0",
        "market_source_id": weather_releases,
        "market_source_name": MARKET_NAME,
        "state": "running",
    }


@pytest.mark.parametrize(
    ("identifier", "change"),
    [
        pytest.param("radar", {}, id="another plugin id"),
        pytest.param("weather", {"listed": False}, id="unlisted"),
        pytest.param("weather", {"latest_stable_version": None}, id="no stable version"),
    ],
)
def test_a_plugin_the_listing_does_not_offer_has_no_page(member_client, weather_releases, identifier, change):
    if change:
        MarketListing.objects.update(**change)

    response = member_client.get(_page_url(weather_releases, identifier))

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "market_listing_not_found"


def test_an_unknown_source_has_no_page(member_client, weather_releases):
    assert member_client.get(_page_url(weather_releases + 1000)).status_code == 404


def test_a_stored_entry_this_epicstaff_no_longer_reads_has_no_page_and_is_logged(
    member_client, weather_releases, log_messages
):
    listing = MarketListing.objects.get()
    MarketListing.objects.filter(pk=listing.pk).update(entry={**listing.entry, "versions": []})

    response = member_client.get(_page_url(weather_releases))

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "market_listing_not_found"
    assert any("no longer reads" in message for message in log_messages)


# ---- the update a SuperAdmin is offered ----


@pytest.fixture
def weather_update_offered(superadmin_client, market, other_market, source_id, market_key, install_from):
    """Weather 0.1.0 installed from the source, which now lists 0.2.0; another source lists the
    same id at 9.0.0. The two sources' ids."""
    market.publish("weather", "0.1.0")
    other_market.publish("weather", "0.1.0")
    other_market.publish("weather", "9.0.0")
    other_id = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    _sync(superadmin_client, source_id)
    _sync(superadmin_client, other_id)
    install_from(source_id, "weather", "0.1.0")
    market.publish("weather", "0.2.0")
    _sync(superadmin_client, source_id)
    return source_id, other_id


def test_a_superadmin_is_offered_the_update_on_the_page_of_the_bound_source_only(
    client_as, superadmin, weather_update_offered
):
    bound, other = weather_update_offered
    client = client_as(superadmin)

    assert client.get(_page_url(bound)).json()["update"] == {
        "version": "0.2.0",
        "channel": "stable",
        "index_expired": False,
    }
    assert client.get(_page_url(other)).json()["update"] is None


def test_the_update_rule_offers_nothing_from_a_source_the_plugin_is_not_bound_to(weather_update_offered):
    _, other = weather_update_offered
    plugin = Plugin.objects.select_related("current_package").get(identifier="weather")
    listing = MarketListing.objects.select_related("source").get(source_id=other, plugin_identifier="weather")

    offered = update_offered(plugin, IndexPlugin.model_validate(listing.entry), listing.source, timezone.now())

    assert offered is None


def test_the_update_says_when_the_source_s_index_has_expired(client_as, superadmin, weather_update_offered):
    bound, _ = weather_update_offered
    MarketSource.objects.filter(pk=bound).update(index_expires_at=timezone.now() - timedelta(seconds=1))

    update = client_as(superadmin).get(_page_url(bound)).json()["update"]

    assert update == {"version": "0.2.0", "channel": "stable", "index_expired": True}


@pytest.mark.parametrize(
    ("seconds_from_now", "expired"), [(-1, True), (0, True), (60, False)], ids=["past", "now", "ahead"]
)
def test_a_stale_source_keeps_its_plugins_listed_and_its_page_says_its_index_expired(
    member_client, weather_releases, seconds_from_now, expired
):
    MarketSource.objects.filter(pk=weather_releases).update(
        index_expires_at=timezone.now() + timedelta(seconds=seconds_from_now)
    )

    listed = member_client.get(STORE_URL).json()
    page = member_client.get(_page_url(weather_releases))

    assert [row["plugin_identifier"] for row in listed["results"]] == ["weather"]
    assert page.status_code == 200
    assert page.json()["source"]["index_expired"] is expired


@pytest.mark.parametrize("user", ["member_only", "admin_acme"])
def test_nobody_but_a_superadmin_is_offered_the_update(request, client_as, acme, weather_update_offered, user):
    bound, _ = weather_update_offered
    client = _in_org(client_as(request.getfixturevalue(user)), acme)

    assert client.get(_page_url(bound)).json()["update"] is None


def test_a_plugin_not_installed_or_installed_from_an_upload_offers_no_update(
    superadmin_client, client_as, superadmin, market, source_id, running_plugin
):
    market.publish("weather", "0.1.0")
    market.publish("radar", "2.0.0")
    _sync(superadmin_client, source_id)
    running_plugin(id="radar", version="1.0.0")
    client = client_as(superadmin)

    assert client.get(_page_url(source_id, "weather")).json()["update"] is None
    assert client.get(_page_url(source_id, "radar")).json()["update"] is None


def test_the_superadmin_page_query_count_is_fixed(client_as, superadmin, acme, weather_update_offered):
    bound, other = weather_update_offered
    client = _in_org(client_as(superadmin), acme)

    # Organization and listing; the bound plugin (with its manifest) and its pending packages
    # and open upgrades; the update's automatic update attempts and automatic upgrades, read
    # once for the page and the organization's block from the listing and source the page
    # holds; the organization's grant and the revocation notices; and the plugins and pending
    # packages the install blocker reads. No image is named.
    assert _queries(client, _page_url(bound)) == 11
    # No plugin is bound to the other source: no organization block, only the install blocker.
    assert _queries(client, _page_url(other)) == 4


# ---- images shared between listings ----


def _name_image_as(market, plugin_id, kind, data, extension):
    """Make the plugin's listing name `data` (already in the market) as its icon or only
    screenshot, at a path whose extension that kind allows: the market's tools would refuse it,
    so the index is signed by hand, as a market that skipped them would."""
    sha256 = hashlib.sha256(data).hexdigest()
    reference = {"path": f"packages/{plugin_id}/media/{sha256}{extension}", "sha256": sha256, "size": len(data)}

    def change(index):
        plugin = next(plugin for plugin in index["plugins"] if plugin["id"] == plugin_id)
        if kind == "icon":
            plugin["icon"] = reference
        else:
            plugin["screenshots"] = [reference]

    market.republish_unreadable_index(change)


def test_an_svg_stored_as_one_listing_s_icon_is_never_shown_as_another_s_screenshot(
    superadmin_client, member_client, market, source_id, media_store
):
    svg = INERT_SVG
    market.publish("radar", "1.0.0")
    market.publish("weather", "0.1.0")
    market.set_listing("radar", icon=svg)
    _name_image_as(market, "weather", "screenshot", svg, ".png")
    _sync(superadmin_client, source_id)

    radar = member_client.get(_page_url(source_id, "radar")).json()
    weather = member_client.get(_page_url(source_id, "weather")).json()

    assert radar["icon_url"] is not None
    assert weather["screenshots"] == []


def test_a_jpeg_stored_as_one_listing_s_screenshot_is_never_shown_as_another_s_icon(
    superadmin_client, member_client, market, source_id, media_store
):
    jpeg = jpeg_image("shared")
    market.publish("alpha", "1.0.0")
    market.publish("bravo", "1.0.0")
    market.set_listing("alpha", screenshots=[jpeg])
    # Stored as alpha's screenshot first: a later listing naming the same bytes as an icon
    # finds them stored and downloads nothing.
    _sync(superadmin_client, source_id)
    _name_image_as(market, "bravo", "icon", jpeg, ".png")
    _sync(superadmin_client, source_id)

    rows = {row["plugin_identifier"]: row for row in member_client.get(STORE_URL).json()["results"]}
    bravo = member_client.get(_page_url(source_id, "bravo")).json()
    alpha = member_client.get(_page_url(source_id, "alpha")).json()

    assert len(alpha["screenshots"]) == 1
    assert rows["bravo"]["icon_url"] is None
    assert bravo["icon_url"] is None


# ---- query counts ----


def _queries(client, url, **query):
    with CaptureQueriesContext(connection) as captured:
        response = client.get(url, query)
    assert response.status_code == 200
    return len(captured)


def test_the_list_query_count_does_not_grow_with_listings_sources_installs_or_grants(
    superadmin_client, member_client, market, other_market, source_id, market_key, install_from, grant_to, acme,
    media_store,
):
    market.publish("alpha", "1.0.0")
    market.set_listing("alpha", categories=("tools",))
    _sync(superadmin_client, source_id)
    grant_to(install_from(source_id, "alpha", "1.0.0"), acme)
    market.publish("alpha", "1.1.0")
    _sync(superadmin_client, source_id)
    one = _queries(member_client, STORE_URL)
    for plugin_id in ("bravo", "charlie", "delta"):
        market.publish(plugin_id, "1.0.0")
        market.set_listing(plugin_id, icon=png_image(plugin_id), categories=("tools",))
        other_market.publish(plugin_id, "1.0.0")
    other_id = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    _sync(superadmin_client, source_id)
    _sync(superadmin_client, other_id)
    grant_to(install_from(source_id, "bravo", "1.0.0"), acme)
    grant_to(install_from(other_id, "charlie", "1.0.0"), acme, state="suspended")
    install_from(source_id, "delta", "1.0.0")
    market.publish("bravo", "1.1.0")
    _sync(superadmin_client, source_id)

    many = _queries(member_client, STORE_URL)
    filtered = _queries(member_client, STORE_URL, q="a", installed="true", in_my_org="true", category="tools")

    assert many == one
    assert filtered == one
    # Membership, the count, the page, the organization's grants; for the grants in use, their
    # plugins with their pending packages and open upgrades, the revocation notices, and the
    # bound listings, sources, automatic update attempts and automatic upgrades of the updates;
    # then the rows' versions and their sources' revocations, for the version each row offers.
    assert one == 14


def test_each_row_says_whether_its_source_s_index_expired_in_the_same_three_queries(
    superadmin_client, member_client, market, other_market, source_id, market_key
):
    market.publish("alpha", "1.0.0")
    other_market.publish("bravo", "1.0.0")
    other_id = _add_source(superadmin_client, OTHER_MARKET_URL, market_key)
    _sync(superadmin_client, source_id)
    _sync(superadmin_client, other_id)
    current = _queries(member_client, STORE_URL)
    MarketSource.objects.filter(pk=source_id).update(index_expires_at=timezone.now())

    with CaptureQueriesContext(connection) as captured:
        rows = member_client.get(STORE_URL).json()["results"]

    assert {row["plugin_identifier"]: row["index_expired"] for row in rows} == {"alpha": True, "bravo": False}
    # Membership, the count, the page, the organization's grants (it has none), the rows'
    # versions and their sources' revocations.
    assert len(captured) == current == 6


def test_the_list_query_count_does_not_grow_with_plugins_installed_from_uploads(
    superadmin_client, member_client, market, source_id, running_plugin
):
    market.publish("alpha", "1.0.0")
    _sync(superadmin_client, source_id)
    running_plugin(id="alpha")
    one = _queries(member_client, STORE_URL)
    for plugin_id in ("bravo", "charlie"):
        market.publish(plugin_id, "1.0.0")
        running_plugin(id=plugin_id)
    _sync(superadmin_client, source_id)

    assert _queries(member_client, STORE_URL) == one


def test_the_page_and_facets_query_counts_are_fixed(member_client, weather_releases):
    assert _queries(member_client, _page_url(weather_releases)) == 3
    assert _queries(member_client, FACETS_URL) == 3


def test_without_an_organization_no_membership_is_read(client_as, member_only, weather_releases):
    client = client_as(member_only)

    # The count, the page, the rows' versions and their sources' revocations.
    assert _queries(client, STORE_URL) == 4
    assert _queries(client, _page_url(weather_releases)) == 2


def test_a_plugin_state_does_not_change_the_page_query_count(member_client, weather_releases, install_from, grant_to, acme):
    grant_to(install_from(weather_releases, "weather", "0.1.0"), acme)
    before = _queries(member_client, _page_url(weather_releases))
    Plugin.objects.filter(identifier="weather").update(state=PluginState.MAINTENANCE)

    assert _queries(member_client, _page_url(weather_releases)) == before


# ---- the organization's block on a page ----


def test_the_page_shows_what_the_installed_version_gives_while_the_listing_offers_a_newer_one(
    client_as, admin_acme, acme, weather_update_offered
):
    bound, _ = weather_update_offered

    page = _in_org(client_as(admin_acme), acme).get(_page_url(bound)).json()

    assert page["release"]["version"] == "0.2.0"
    organization = page["organization"]
    assert (page["organization_status"], organization["status"], organization["actions"]) == (
        "available",
        "available",
        ["add"],
    )
    assert organization["installed_release"]["version"] == "0.1.0"
    assert organization["installed_release"]["user_permissions"] == [
        {
            "action": "read",
            "label": "View",
            "description": "Open Weather and see forecasts.",
            "defaults": {"org_admin": True, "member": True, "viewer": False},
        }
    ]
    assert (organization["pending_version"], organization["pending_reason"]) == ("0.2.0", "awaiting_superadmin")


def test_a_newer_version_an_automatic_source_installs_by_itself_says_so(client_as, admin_acme, acme, weather_update_offered):
    bound, _ = weather_update_offered
    MarketSource.objects.filter(pk=bound).update(update_policy="automatic")

    organization = _in_org(client_as(admin_acme), acme).get(_page_url(bound)).json()["organization"]

    assert (organization["pending_version"], organization["pending_reason"]) == ("0.2.0", "installs_automatically")


def test_an_added_plugin_its_source_offers_a_newer_version_of_is_update_pending(
    client_as, admin_acme, acme, weather_update_offered, grant_to
):
    bound, other = weather_update_offered
    grant_to(Plugin.objects.get(identifier="weather"), acme)
    client = _in_org(client_as(admin_acme), acme)

    page = client.get(_page_url(bound)).json()
    rows = {row["source"]["id"]: row["organization_status"] for row in client.get(STORE_URL).json()["results"]}

    assert (page["organization_status"], page["organization"]["pending_version"]) == ("update_pending", "0.2.0")
    assert page["organization"]["actions"] == ["remove"]
    assert rows == {bound: "update_pending", other: "unavailable"}


def test_a_member_s_page_offers_the_request(member_client, admin_acme, weather_releases, install_from, smtp_relay):
    install_from(weather_releases, "weather", "0.1.0")

    organization = member_client.get(_page_url(weather_releases)).json()["organization"]

    assert (organization["status"], organization["actions"]) == ("available", ["request"])
    assert (organization["request"], organization["request_blocked"], organization["add_blocked"]) == (None, None, None)


def test_the_member_page_query_count_is_fixed(member_client, admin_acme, weather_update_offered, grant_to, acme, smtp_relay):
    bound, _ = weather_update_offered

    available = _queries(member_client, _page_url(bound))
    grant_to(Plugin.objects.get(identifier="weather"), acme)
    added = _queries(member_client, _page_url(bound))

    # The membership; the listing; the bound plugin (with its manifest) and its pending packages
    # and open upgrades; the update's automatic update attempts and automatic upgrades; the
    # caller's role and its permissions; the grant, the revocation notices and the member's
    # own request; while it is available, also who could receive a request.
    assert (available, added) == (13, 12)
