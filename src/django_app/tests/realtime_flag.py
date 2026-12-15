"""Running a test with the voice feature switched on or off, as a server started with that flag.

The voice routes are mounted when the root URLconf is imported, so switching the flag means
reading the URLconf again, both on entering and on leaving.
"""

from contextlib import contextmanager
from importlib import import_module, reload

from django.conf import settings
from django.test import override_settings
from django.urls import clear_url_caches


def _reload_root_urlconf() -> None:
    clear_url_caches()
    reload(import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@contextmanager
def realtime_switched(enabled: bool):
    """Set REALTIME_ENABLED to `enabled` and mount the URLs as at start-up with it."""
    try:
        with override_settings(REALTIME_ENABLED=enabled):
            _reload_root_urlconf()
            yield
    finally:
        _reload_root_urlconf()
