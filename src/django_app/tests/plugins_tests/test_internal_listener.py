"""Which plugin listener a request came through: either, the internal one, or the development one."""

import pytest
from django.test import RequestFactory
from plugins.identity.internal_listener import (
    came_through_a_plugin_listener,
    came_through_development_listener,
    came_through_internal_listener,
)

SECRET = "s" * 32
MISSING = object()


@pytest.fixture(autouse=True)
def gateway_secret(settings):
    settings.PLUGINS_GATEWAY_SECRET = SECRET


def _request(secret=SECRET, development_header=MISSING):
    headers = {}
    if secret is not None:
        headers["HTTP_X_PLUGIN_NETWORK_SECRET"] = secret
    if development_header is not MISSING:
        headers["HTTP_X_PLUGIN_DEVELOPMENT_LISTENER"] = development_header
    return RequestFactory().get("/", **headers)


def _listeners(request) -> tuple[bool, bool, bool]:
    return (
        came_through_a_plugin_listener(request),
        came_through_internal_listener(request),
        came_through_development_listener(request),
    )


@pytest.mark.parametrize(
    ("secret", "development_header", "expected"),
    [
        (SECRET, MISSING, (True, True, False)),
        (SECRET, "1", (True, False, True)),
        (SECRET, "true", (True, False, False)),
        (None, MISSING, (False, False, False)),
        (SECRET[:-1], MISSING, (False, False, False)),
        ("wrong", "1", (False, False, False)),
    ],
    ids=["internal", "development", "other-development-value", "missing-secret", "secret-prefix", "wrong-secret-development"],
)
def test_which_listener_a_request_came_through(secret, development_header, expected):
    assert _listeners(_request(secret=secret, development_header=development_header)) == expected


def test_no_listener_is_trusted_while_the_secret_is_unconfigured(settings):
    settings.PLUGINS_GATEWAY_SECRET = "none"

    assert _listeners(_request(secret="none")) == (False, False, False)
