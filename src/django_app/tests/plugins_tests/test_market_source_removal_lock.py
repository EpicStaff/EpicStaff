"""Removing a market source takes the source's row before it touches its packages and plugins.

An install and an approval lock the source, then the plugin and its package. Removing the source
updates those rows (SET_NULL) and deletes the source; unless it locks the source first, the two
take the rows in opposite orders and Postgres ends one of them as a deadlock. Two connections at
once (`lock_concurrency`).
"""

import threading

import pytest
from django.db import DatabaseError, transaction
from plugins.market.market_source_service import MarketSourceService
from plugins.models import MarketSource, Plugin, PluginPackage

from tests.plugins_tests.lock_concurrency import Side, wait_until_blocked_or_done

pytestmark = pytest.mark.django_db(transaction=True)

SOURCE_URL = "https://market.example/epicstaff/"


@pytest.fixture
def pending_market_package():
    """A source and a package from it waiting for review, committed."""
    source = MarketSource.objects.create(base_url=SOURCE_URL, name="Example market", market_document={})
    plugin = Plugin.objects.create(identifier="weather", name="Weather", description="Forecasts.")
    package = PluginPackage.objects.create(
        plugin=plugin,
        version="0.1.0",
        sha256="0" * 64,
        size=1,
        storage_key="packages/weather/0.1.0/x.esplugin",
        manifest={},
        trust="trusted",
        signature_status="valid",
        icon_bytes=b"",
        icon_media_type="image/svg+xml",
        market_source=source,
        market_source_url=SOURCE_URL,
    )
    return source, package


def test_a_removal_waiting_for_the_source_has_not_locked_its_packages_yet(pending_market_package):
    source, package = pending_market_package
    source_locked = threading.Event()
    removal_blocked = threading.Event()

    def hold_the_source_as_an_install_does():
        with transaction.atomic():
            list(MarketSource.objects.select_for_update().filter(pk=source.pk).values_list("pk"))
            source_locked.set()
            assert removal_blocked.wait(15), "the removal never waited for the source"
            # What an install or approval does next: the package's row. A removal that already
            # set its source to NULL holds it, and would then wait for the source: a deadlock.
            try:
                list(PluginPackage.objects.select_for_update(nowait=True).filter(pk=package.pk).values_list("pk"))
            except DatabaseError:
                return "the removal holds the package's row"
            return "the package's row is free"

    holder = Side("install holding the source", hold_the_source_as_an_install_does)
    removal = Side("source removal", lambda: MarketSourceService().remove(source.pk, actor=None))
    holder.start()
    assert source_locked.wait(15)
    removal.start()
    wait_until_blocked_or_done(removal)
    removal_blocked.set()
    holder.join(30)
    removal.join(30)

    assert (holder.error, removal.error) == (None, None)
    assert holder.result == "the package's row is free"
    assert not MarketSource.objects.exists()
    package.refresh_from_db()
    assert (package.market_source_id, package.market_source_url) == (None, SOURCE_URL)
