"""WEBHOOK_PUBLIC_BASE_URL: the public address direct webhook URLs are built from.

Invariant: the setting is a scheme, a host and an optional port, and nothing else. Every
direct webhook URL is this value plus a route, so a path, query, credentials or a missing
scheme would end up in URLs handed to senders; django_app refuses to start instead.
"""

import importlib
from collections.abc import Callable, Iterator
from types import ModuleType

import pytest
from django.core.exceptions import ImproperlyConfigured

import django_app.settings.webhook as webhook_settings
from django_app.settings import env

VARIABLE = "WEBHOOK_PUBLIC_BASE_URL"


@pytest.fixture
def load_settings() -> Iterator[Callable[[str], ModuleType]]:
    """Re-run the settings module with the given value, and put the real one back after."""
    original = env._envs.get(VARIABLE)

    def _load(value: str) -> ModuleType:
        env._envs[VARIABLE] = value
        return importlib.reload(webhook_settings)

    yield _load

    if original is None:
        env._envs.pop(VARIABLE, None)
    else:
        env._envs[VARIABLE] = original
    importlib.reload(webhook_settings)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://localhost", "http://localhost"),
        ("https://epicstaff.example.com", "https://epicstaff.example.com"),
        ("https://epicstaff.example.com:8443", "https://epicstaff.example.com:8443"),
        ("https://epicstaff.example.com/", "https://epicstaff.example.com"),
        ("  https://epicstaff.example.com  ", "https://epicstaff.example.com"),
        # The scheme is lower-cased, so a later comparison with "https" cannot miss it.
        ("HTTPS://epicstaff.example.com", "https://epicstaff.example.com"),
        ("https://[::1]:8443", "https://[::1]:8443"),
    ],
    ids=["http", "https", "port", "trailing-slash", "whitespace", "upper-case-scheme", "ipv6"],
)
def test_a_scheme_host_and_optional_port_is_kept_without_a_trailing_slash(
    load_settings, value, expected
):
    assert load_settings(value).WEBHOOK_PUBLIC_BASE_URL == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "epicstaff.example.com",
        "https://",
        "ftp://epicstaff.example.com",
        "https://epicstaff.example.com/hooks",
        "https://epicstaff.example.com?org=1",
        "https://epicstaff.example.com#top",
        "https://user:password@epicstaff.example.com",
        "https://epicstaff.example.com:port",
        "https://epicstaff.example.com:0",
        "https://epicstaff example.com",
    ],
    ids=[
        "empty",
        "no-scheme",
        "no-host",
        "other-scheme",
        "path",
        "query",
        "fragment",
        "credentials",
        "port-not-a-number",
        "port-zero",
        "space-in-host",
    ],
)
def test_anything_else_stops_django_from_starting_and_names_the_variable(load_settings, value):
    with pytest.raises(ImproperlyConfigured, match=VARIABLE):
        load_settings(value)
