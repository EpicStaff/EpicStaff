"""Start-up checks plugins.E001-E016, W001 and W002, which run only while the plugin platform is on."""

import ipaddress

import pytest
from django.core import checks
from django.core.management import call_command
from django.core.management.base import SystemCheckError
from epicstaff_plugin.signing import generate_secret_key
from plugins.checks import check_plugin_platform_settings

from tests.plugins_tests.host_template_cases import ACCEPTED, REFUSED

KEY = generate_secret_key().public_key.to_text()
OTHER_KEY = generate_secret_key().public_key.to_text()
PLATFORM_MAXIMUMS = {
    "PLUGINS_MAX_PROCESS_MEMORY_MB": "1024",
    "PLUGINS_MAX_DB_CONNECTIONS": "20",
    "PLUGINS_MAX_STATEMENT_TIMEOUT_SECONDS": "60",
    "PLUGINS_MAX_REQUESTS_PER_MINUTE": "600",
    "PLUGINS_MAX_PUBLIC_REQUESTS_PER_MINUTE": "120",
    "PLUGINS_MAX_REQUEST_BODY_MB": "20",
}


@pytest.fixture
def valid_platform(settings):
    """A correct local development setup: every check is quiet."""
    settings.PLUGINS_ENABLED = True
    settings.REFRESH_COOKIE_SECURE = False
    settings.PLUGINS_HOST_TEMPLATE = "{id}.plugins.epicstaff.localhost"
    settings.FRONTEND_BASE_URL = "http://epicstaff.localhost"
    settings.PLUGINS_TRUSTED_SIGNING_KEYS = []
    settings.CORS_ALLOWED_ORIGINS = []
    settings.PLUGINS_GATEWAY_SECRET = "g" * 32
    settings.PLUGINS_NODE_KEY = "k" * 32
    settings.PLUGINS_NODE_UID_RANGE = "20000-20999"
    for setting, value in PLATFORM_MAXIMUMS.items():
        setattr(settings, setting, value)
    settings.PLUGINS_GRACE_PERIOD_DAYS = "30"
    settings.PLUGINS_MARKET_SYNC_INTERVAL_MINUTES = "60"
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = False
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS = "none"
    return settings


def _ids():
    return [error.id for error in check_plugin_platform_settings(None)]


def _https(settings, template="{id}.plugins.example.com", frontend_url="https://epicstaff.example.com"):
    settings.REFRESH_COOKIE_SECURE = True
    settings.PLUGINS_HOST_TEMPLATE = template
    settings.FRONTEND_BASE_URL = frontend_url


def test_a_valid_local_development_setup_passes(valid_platform):
    assert _ids() == []


def test_a_valid_https_setup_passes(valid_platform):
    _https(valid_platform, frontend_url="https://epicstaff.example.com:8443")
    valid_platform.PLUGINS_TRUSTED_SIGNING_KEYS = [f"release:{KEY}", f"backup:{OTHER_KEY}"]

    assert _ids() == []


def test_nothing_is_checked_while_the_platform_is_off(valid_platform):
    valid_platform.PLUGINS_ENABLED = False
    valid_platform.PLUGINS_HOST_TEMPLATE = "{id}.plugins.invalid"
    valid_platform.FRONTEND_BASE_URL = "not a url"
    valid_platform.PLUGINS_TRUSTED_SIGNING_KEYS = ["broken"]
    valid_platform.PLUGINS_GRACE_PERIOD_DAYS = "abc"
    valid_platform.PLUGINS_MARKET_SYNC_INTERVAL_MINUTES = "abc"
    valid_platform.PLUGINS_MARKET_INTERNAL_NETWORKS = "0.0.0.0/0"
    valid_platform.PLUGINS_DEV_MODE = True
    valid_platform.PLUGINS_DEV_API_PORT = "abc"

    assert _ids() == []


def test_e001_plain_http_outside_localhost(valid_platform):
    valid_platform.PLUGINS_HOST_TEMPLATE = "{id}.plugins.example.com"
    valid_platform.FRONTEND_BASE_URL = "https://epicstaff.example.com"

    assert _ids() == ["plugins.E001"]


def test_the_checks_stop_management_commands(valid_platform):
    valid_platform.PLUGINS_HOST_TEMPLATE = "{id}.plugins.example.com"

    with pytest.raises(SystemCheckError, match="plugins.E001"):
        call_command("check")


# The templates are shared with envtool and nginx (src/shared/plugin_host_template_cases.txt).
@pytest.mark.parametrize("template", [template for template, _rule in REFUSED])
def test_e002_refuses_the_shared_invalid_templates(valid_platform, template):
    _https(valid_platform, template=template)

    assert _ids() == ["plugins.E002"]


@pytest.mark.parametrize("template", ACCEPTED)
def test_e002_accepts_the_shared_valid_templates(valid_platform, template):
    _https(valid_platform, template=template)

    assert _ids() == []


@pytest.mark.parametrize(
    "url",
    [
        "ftp://epicstaff.example.com",
        "http://epicstaff.example.com",
        "https://epicstaff.example.com/app",
        'https://epicstaff.test" always; add_header X-Injected 1; #',
        "https://10.0.0.1",
    ],
    ids=["not-http", "plain-http", "with-a-path", "header-injection", "an-ip-address"],
)
def test_e003_a_frontend_url_that_is_not_an_https_origin_outside_localhost(valid_platform, url):
    valid_platform.FRONTEND_BASE_URL = url

    assert _ids() == ["plugins.E003"]


def test_e003_accepts_any_case_a_port_and_a_trailing_slash(valid_platform):
    _https(valid_platform, frontend_url="HTTPS://EpicStaff.Example.com:8443/")

    assert _ids() == []


@pytest.mark.parametrize(
    "entries",
    [
        [f"release:{KEY[:-4]}"],
        [f"release:{KEY}", f"release:{OTHER_KEY}"],
        [f"release:{KEY}", f"backup:{KEY}"],
    ],
    ids=["truncated key", "repeated name", "repeated key"],
)
def test_e004_malformed_or_repeated_trusted_keys(valid_platform, entries):
    valid_platform.PLUGINS_TRUSTED_SIGNING_KEYS = entries

    assert _ids() == ["plugins.E004"]


@pytest.mark.parametrize(
    ("template", "origins", "errors"),
    [
        ("{id}.plugins.epicstaff.localhost", ["http://weather.plugins.epicstaff.localhost"], ["plugins.E005"]),
        (
            "{id}.plugins.epicstaff.localhost",
            ["http://localhost:4200", "https://A.Plugins.Epicstaff.Localhost:8443"],
            ["plugins.E005"],
        ),
        ("{id}-app.example.com", ["https://weather-app.example.com"], ["plugins.E005"]),
        ("{id}-app.example.com", ["https://epicstaff.example.com", "https://app.example.com"], []),
    ],
    ids=["a plugin host", "among others, any case", "a flat-zone plugin host", "the flat zone's other hosts"],
)
def test_e005_a_cors_origin_in_the_plugin_zone(valid_platform, template, origins, errors):
    if template != valid_platform.PLUGINS_HOST_TEMPLATE:
        _https(valid_platform, template=template)
    valid_platform.CORS_ALLOWED_ORIGINS = origins

    assert _ids() == errors


@pytest.mark.parametrize("value", ["none", "x" * 31])
def test_e006_a_missing_or_short_gateway_secret(valid_platform, value):
    valid_platform.PLUGINS_GATEWAY_SECRET = value

    assert _ids() == ["plugins.E006"]


@pytest.mark.parametrize("value", ["none", "x" * 31])
def test_e007_a_missing_or_short_node_key(valid_platform, value):
    valid_platform.PLUGINS_NODE_KEY = value

    assert _ids() == ["plugins.E007"]


@pytest.mark.parametrize(
    ("value", "errors"),
    [
        ("abc-def", ["plugins.E008"]),
        ("20999-20000", ["plugins.E008"]),
        ("10000-10999", ["plugins.E008"]),
        ("50000-60000", ["plugins.E008"]),
        ("10001-10010", []),
        ("59990-59999", []),
    ],
)
def test_e008_the_node_uid_range(valid_platform, value, errors):
    valid_platform.PLUGINS_NODE_UID_RANGE = value

    assert _ids() == errors


@pytest.mark.parametrize(
    ("setting", "value"),
    [("PLUGINS_MAX_DB_CONNECTIONS", "0"), ("PLUGINS_MAX_REQUEST_BODY_MB", "1.5"), ("PLUGINS_MAX_PROCESS_MEMORY_MB", "lots")],
)
def test_e009_a_platform_maximum_that_is_not_a_positive_integer(valid_platform, setting, value):
    setattr(valid_platform, setting, value)

    assert _ids() == ["plugins.E009"]


@pytest.mark.parametrize(
    ("frontend_url", "template", "errors"),
    [
        ("https://plugins.example.com", "{id}.plugins.example.com", ["plugins.E010"]),
        ("https://epicstaff.plugins.example.com", "{id}.plugins.example.com", ["plugins.E010"]),
        ("https://staff-app.example.com", "{id}-app.example.com", ["plugins.E010"]),
        ("https://xplugins.example.com", "{id}.plugins.example.com", []),
        ("https://epicstaff.example.com", "{id}-app.example.com", []),
    ],
    ids=["the-parent-itself", "a-host-under-it", "a-host-of-the-suffix-shape", "a-look-alike-suffix", "a-sibling-in-a-flat-zone"],
)
def test_e010_epicstaff_s_host_inside_the_plugin_zone(valid_platform, frontend_url, template, errors):
    _https(valid_platform, template=template, frontend_url=frontend_url)

    assert _ids() == errors


@pytest.mark.parametrize(
    ("frontend_url", "template"),
    [("https://staff.acme.io", "{id}-app.acme.com"), ("http://epicstaff.localhost", "{id}.plugins.localhost")],
    ids=["moved-to-another-domain", "two-localhost-sites"],
)
def test_e014_epicstaff_and_the_plugin_hosts_on_different_sites(valid_platform, frontend_url, template):
    _https(valid_platform, template=template, frontend_url=frontend_url)

    assert _ids() == ["plugins.E014"]


@pytest.mark.parametrize(("value", "errors"), [("0", ["plugins.E011"]), ("3651", ["plugins.E011"]), ("abc", ["plugins.E011"]), ("1", []), ("3650", [])])
def test_e011_a_grace_period_of_one_to_3650_days(valid_platform, value, errors):
    valid_platform.PLUGINS_GRACE_PERIOD_DAYS = value

    assert _ids() == errors


@pytest.mark.parametrize("value", ["4", "0", "-5", "abc", "1441", "7.5", ""])
def test_e015_a_market_sync_interval_outside_five_to_1440_minutes(valid_platform, value):
    valid_platform.PLUGINS_MARKET_SYNC_INTERVAL_MINUTES = value

    errors = check_plugin_platform_settings(None)

    assert [error.id for error in errors] == ["plugins.E015"]
    assert errors[0].msg == "PLUGINS_MARKET_SYNC_INTERVAL_MINUTES must be a whole number from 5 to 1440."


@pytest.mark.parametrize("value", ["5", "60", "1440", " 30 "])
def test_e015_accepts_five_to_1440_minutes(valid_platform, value):
    valid_platform.PLUGINS_MARKET_SYNC_INTERVAL_MINUTES = value

    assert _ids() == []



# Django's own container network as these checks see it, whatever host runs them.
OWN_NETWORKS = (ipaddress.ip_network("172.18.0.0/16"), ipaddress.ip_network("172.18.0.1/32"))


@pytest.fixture(autouse=True)
def own_container_networks(monkeypatch):
    monkeypatch.setattr("plugins.checks.container_networks", lambda: OWN_NETWORKS)


@pytest.fixture
def internal_networks_on(valid_platform):
    valid_platform.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = True
    valid_platform.PLUGINS_MARKET_INTERNAL_NETWORKS = "192.168.110.80/32"
    return valid_platform


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        ("0.0.0.0/0", "covers every address"),
        ("::/0", "covers every address"),
        ("127.0.0.0/8", "covers loopback, link-local or unspecified addresses"),
        ("0.0.0.0/1", "covers loopback, link-local or unspecified addresses"),
        ("169.254.0.0/16", "covers loopback, link-local or unspecified addresses"),
        ("169.254.169.254/32", "covers loopback, link-local or unspecified addresses"),
        ("fe80::/10", "covers loopback, link-local or unspecified addresses"),
        ("::/1", "covers loopback, link-local or unspecified addresses"),
        ("192.168.1.0/16", "is not a network in CIDR form with its host bits zero, such as 192.168.0.0/16"),
        ("market.internal.example", "is not a network in CIDR form with its host bits zero, such as 192.168.0.0/16"),
        ("", "is not a network in CIDR form with its host bits zero, such as 192.168.0.0/16"),
    ],
)
def test_e016_a_network_covering_loopback_link_local_or_everything_or_not_a_cidr(internal_networks_on, entry, problem):
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS = f"192.168.110.80/32, {entry}"

    errors = check_plugin_platform_settings(None)

    assert [(error.id, error.msg) for error in errors] == [
        ("plugins.E016", f"PLUGINS_MARKET_INTERNAL_NETWORKS lists {entry!r}, which {problem}.")
    ]


def test_e016_a_list_of_networks_while_the_switch_is_off(valid_platform):
    valid_platform.PLUGINS_MARKET_INTERNAL_NETWORKS = "192.168.110.80/32"

    errors = check_plugin_platform_settings(None)

    assert [(error.id, error.msg) for error in errors] == [
        (
            "plugins.E016",
            "PLUGINS_MARKET_INTERNAL_NETWORKS is set, but PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED is false: no "
            "market source can be on the internal network.",
        )
    ]


@pytest.mark.parametrize("value", ["none", "", "  "])
def test_e016_the_switch_on_without_a_list_of_networks(internal_networks_on, value):
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS = value

    errors = check_plugin_platform_settings(None)

    assert [(error.id, error.msg) for error in errors] == [
        (
            "plugins.E016",
            "PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED is true, but PLUGINS_MARKET_INTERNAL_NETWORKS lists no "
            "network: name the networks your markets are on.",
        )
    ]


@pytest.mark.parametrize("value", ["192.168.110.80/32", " 10.0.0.0/8 , 100.64.0.0/10, fd00::/8 ", "8.8.8.0/24"])
def test_e016_accepts_networks_that_leave_out_loopback_and_link_local(internal_networks_on, value):
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS = value

    assert _ids() == []


@pytest.mark.parametrize("value", ["none", ""])
def test_e016_the_switch_off_without_a_list_is_valid(valid_platform, value):
    valid_platform.PLUGINS_MARKET_INTERNAL_NETWORKS = value

    assert _ids() == []


@pytest.mark.parametrize("entry", ["172.16.0.0/12", "172.18.5.0/24", "172.18.0.1/32"])
def test_w002_a_network_overlapping_the_container_s_own_network_warns(internal_networks_on, entry):
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS = f"192.168.110.80/32, {entry}"

    [message] = check_plugin_platform_settings(None)

    assert (message.id, message.level) == ("plugins.W002", checks.WARNING)
    assert message.msg.startswith(f"PLUGINS_MARKET_INTERNAL_NETWORKS lists {entry!r}, which overlaps this container's own network (")


def test_w002_is_quiet_on_a_host_whose_networks_are_unknown(internal_networks_on, monkeypatch):
    monkeypatch.setattr("plugins.checks.container_networks", lambda: ())
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS = "172.16.0.0/12"

    assert _ids() == []


# ---- plugin development mode: E012, E013 and W001 ----


@pytest.fixture
def development_platform(valid_platform):
    """A local development deployment with development mode on, under compose: only the warning
    is given.

    DEBUG is set explicitly, because the test runner forces it off. The loopback marker is
    what docker-compose.plugins-dev.yaml sets.
    """
    valid_platform.PLUGINS_DEV_MODE = True
    valid_platform.PLUGINS_DEV_API_PORT = "8082"
    valid_platform.RUN_IN_DOCKER = True
    valid_platform.PLUGINS_DEV_LOOPBACK_ONLY = True
    valid_platform.DEBUG = True
    return valid_platform


def test_development_mode_on_a_local_development_deployment_only_warns(development_platform):
    assert _ids() == ["plugins.W001"]
    call_command("check")


def test_e012_development_mode_without_debug(development_platform):
    development_platform.DEBUG = False

    assert _ids() == ["plugins.E012"]


def test_e012_plugin_hosts_outside_localhost(development_platform):
    # A secure cookie, so the plain-http check (E001) stays quiet. EpicStaff stays on
    # epicstaff.localhost, so the plugin hosts are another site as well (E014).
    development_platform.REFRESH_COOKIE_SECURE = True
    development_platform.PLUGINS_HOST_TEMPLATE = "{id}.plugins.example.com"

    assert _ids() == ["plugins.E014", "plugins.E012"]


def test_e012_an_epicstaff_host_outside_localhost(development_platform):
    _https(development_platform)

    assert _ids() == ["plugins.E012"]


def test_e012_development_mode_without_the_development_compose_file_stops_management_commands(development_platform):
    development_platform.PLUGINS_DEV_LOOPBACK_ONLY = False

    assert _ids() == ["plugins.E012"]
    with pytest.raises(SystemCheckError, match="plugins.E012"):
        call_command("check")


@pytest.fixture
def development_on_the_host(development_platform):
    """manage.py run on the host: it reads src/.env, whose PLUGINS_DEV_MODE is the compose
    stack's, and no compose file set the loopback marker."""
    development_platform.RUN_IN_DOCKER = False
    development_platform.PLUGINS_DEV_LOOPBACK_ONLY = False
    return development_platform


def test_on_the_host_the_loopback_marker_is_not_checked(development_on_the_host):
    assert _ids() == ["plugins.W001"]
    call_command("check")


def test_on_the_host_debug_is_still_checked(development_on_the_host):
    development_on_the_host.DEBUG = False

    assert _ids() == ["plugins.E012"]


@pytest.mark.parametrize(
    ("value", "errors"),
    [
        ("1023", ["plugins.E013"]),
        ("65536", ["plugins.E013"]),
        ("abc", ["plugins.E013"]),
        ("1024", ["plugins.W001"]),
        ("65535", ["plugins.W001"]),
    ],
)
def test_e013_a_development_api_port_from_1024_to_65535(development_platform, value, errors):
    development_platform.PLUGINS_DEV_API_PORT = value

    assert _ids() == errors


def test_with_development_mode_off_neither_debug_nor_the_api_port_is_checked(development_platform):
    development_platform.PLUGINS_DEV_MODE = False
    development_platform.DEBUG = False
    development_platform.PLUGINS_DEV_API_PORT = "abc"

    assert _ids() == []
