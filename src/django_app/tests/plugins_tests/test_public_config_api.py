"""Public platform config, icon and app menu icons of a running plugin."""

import pytest
from plugins.models import Plugin, PluginState

from tests.error_envelope import error_codes
from tests.plugins_tests.conftest import mark_running, upload_file
from tests.plugins_tests.package_builder import (
    ICON_SVG,
    MENU_ICON_PNG,
    MENU_ICON_SVG,
    PNG_ICON,
    SAMPLE_NAVIGATION,
    build_package,
    menu_manifest,
    menu_spa,
    sample_files,
    sample_manifest,
)

MENU_ICON_URL = "/api/plugin-public/weather/icons/forecast.svg/"
ICON_HEADERS = {
    "Cache-Control": "public, max-age=3600",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
}
PUBLIC_PATHS = ["config", "icon", "icons/forecast.svg"]

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]


def _assert_not_found(response):
    assert response.status_code == 404
    assert error_codes(response.json()) == ["plugin_not_found"]


def test_the_config_of_a_running_plugin_ignores_a_bad_login_token(anonymous_client, running_plugin):
    running_plugin()
    anonymous_client.credentials(HTTP_AUTHORIZATION="Bearer not-a-token")

    response = anonymous_client.get("/api/plugin-public/weather/config/")

    assert response.status_code == 200
    assert response.json() == {
        "plugin": {"identifier": "weather", "name": "Weather", "version": "0.1.0"},
        "epicstaff_origin": "http://epicstaff.localhost",
        "frame_protocol": 1,
        "api_base": "/api/",
        "login": None,
    }


def test_a_plugin_with_a_backend_names_the_login_urls_on_epicstaff_s_origin_with_its_port(
    anonymous_client, backend_plugin, settings
):
    # Installed first, under the local hosts: only EpicStaff's own origin matters here.
    mark_running(backend_plugin())
    settings.FRONTEND_BASE_URL = "https://epicstaff.example.com:8443"
    settings.PLUGINS_HOST_TEMPLATE = "{id}.plugins.example.com"

    body = anonymous_client.get("/api/plugin-public/weather/config/").json()

    assert body["epicstaff_origin"] == "https://epicstaff.example.com:8443"
    assert body["login"] == {
        "authorize_url": "https://epicstaff.example.com:8443/api/auth/plugin-authorize/",
        "token_url": "https://epicstaff.example.com:8443/api/auth/plugin-token/",
    }


@pytest.mark.parametrize(
    ("path", "content", "media_type"),
    [
        ("icon", ICON_SVG, "image/svg+xml"),
        ("icons/forecast.svg", MENU_ICON_SVG, "image/svg+xml"),
        ("icons/places.png", MENU_ICON_PNG, "image/png"),
    ],
)
def test_an_icon_is_served_with_the_icon_headers(anonymous_client, running_plugin, path, content, media_type):
    running_plugin(spa=menu_spa())

    response = anonymous_client.get(f"/api/plugin-public/weather/{path}/", {"v": "0.1.0"})

    assert response.status_code == 200
    assert response.content == content
    assert response["Content-Type"] == media_type
    assert {header: response[header] for header in ICON_HEADERS} == ICON_HEADERS


def test_a_png_icon_is_served_as_png(anonymous_client, installation, superadmin):
    manifest = sample_manifest(icon="icon.png")
    data = build_package({**sample_files(manifest), "icon.png": PNG_ICON}, manifest=manifest)
    package = installation.upload(upload_file(data), len(data), superadmin)
    installation.approve(package.pk, superadmin, untrusted_acknowledged=True)

    response = anonymous_client.get("/api/plugin-public/weather/icon/")

    assert response.content == PNG_ICON
    assert response["Content-Type"] == "image/png"


@pytest.mark.parametrize("path", PUBLIC_PATHS)
def test_an_unknown_plugin_is_not_found(anonymous_client, path):
    _assert_not_found(anonymous_client.get(f"/api/plugin-public/missing/{path}/"))


@pytest.mark.parametrize("path", PUBLIC_PATHS)
def test_a_plugin_waiting_for_review_is_not_found(anonymous_client, installation, superadmin, path):
    data = build_package(manifest=menu_manifest())
    installation.upload(upload_file(data), len(data), superadmin)

    _assert_not_found(anonymous_client.get(f"/api/plugin-public/weather/{path}/"))


@pytest.mark.parametrize(("state", "status_code"), [(PluginState.FAILED, 404), (PluginState.MAINTENANCE, 200)])
@pytest.mark.parametrize("path", PUBLIC_PATHS)
def test_a_stopped_plugin_is_served_only_while_it_is_upgraded(anonymous_client, running_plugin, state, status_code, path):
    plugin = running_plugin(spa=menu_spa())
    Plugin.objects.filter(pk=plugin.pk).update(state=state)

    assert anonymous_client.get(f"/api/plugin-public/weather/{path}/").status_code == status_code


@pytest.mark.parametrize("file_name", ["unknown.svg", "icon.svg", "..", "forecast.SVG"])
def test_a_file_the_menu_does_not_name_is_not_found(anonymous_client, running_plugin, file_name):
    running_plugin(spa=menu_spa())

    _assert_not_found(anonymous_client.get(f"/api/plugin-public/weather/icons/{file_name}/"))


def test_only_the_current_package_s_menu_icons_are_served(anonymous_client, running_plugin, installation, superadmin):
    running_plugin(spa=menu_spa())
    redrawn = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/></svg>'
    newer = menu_manifest(
        [*SAMPLE_NAVIGATION, {"label": "Alerts", "path": "/alerts", "icon": "icons/alerts.svg"}], version="0.2.0"
    )
    data = build_package({**sample_files(newer), "icons/forecast.svg": redrawn}, manifest=newer)
    installation.upload(upload_file(data), len(data), superadmin)

    served = anonymous_client.get(MENU_ICON_URL)

    assert served.status_code == 200
    assert served.content == MENU_ICON_SVG
    _assert_not_found(anonymous_client.get("/api/plugin-public/weather/icons/alerts.svg/"))


def test_another_plugin_s_menu_icon_is_not_served_under_this_plugin(anonymous_client, running_plugin):
    running_plugin(spa=menu_spa())
    running_plugin(id="forecast", name="Forecast")

    _assert_not_found(anonymous_client.get("/api/plugin-public/forecast/icons/forecast.svg/"))
