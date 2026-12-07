import importlib
from contextlib import contextmanager

import pytest
from django.test import Client, override_settings
from django.urls import clear_url_caches

import django_app.urls
import django_app.yasg

# Nothing here touches the database, but tests/conftest.py has a session-scoped autouse
# `flush_test_db_once` fixture whose flush would target the real `crew` dev database
# unless a test pulls in proper test-database setup.
pytestmark = pytest.mark.django_db


def _rebuild_urlconf() -> None:
    """Re-import the URL modules so yasg's import-time DEBUG check runs again."""
    importlib.reload(django_app.yasg)
    importlib.reload(django_app.urls)
    clear_url_caches()


@contextmanager
def debug(enabled: bool):
    """Rebuild the URLconf with DEBUG set to the given value, restoring it on exit."""
    with override_settings(DEBUG=enabled):
        _rebuild_urlconf()
        yield
    _rebuild_urlconf()


@pytest.mark.parametrize("enabled", [True, False], ids=["debug", "production"])
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/schema/"),
        ("get", "/swagger/"),
        ("get", "/rapidoc/"),
        ("post", "/api/auth/swagger-token/"),
    ],
)
def test_api_docs_and_swagger_token_are_served_only_in_debug(enabled, method, path):
    with debug(enabled=enabled):
        response = getattr(Client(), method)(
            path, data={"username": "nobody@example.com", "password": "wrong-password"}
        )

    assert (response.status_code != 404) is enabled
