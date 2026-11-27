"""plugins 0015 fills the Store's new listing columns from each stored entry.

An entry stored before it named its images by bare path, with no hash or size: those images are
dropped from the entry, so it still reads as the market protocol, and the listing has none until
a sync brings hashed ones. An entry that already names hashed images keeps them.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from epicstaff_plugin.contracts.market import IndexPlugin

BEFORE = [("plugins", "0014_market_install_provenance")]
AFTER = [("plugins", "0015_market_store_media")]
ICON_SHA256 = "a" * 64
SCREENSHOT_SHA256 = "b" * 64


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _leaves():
    return MigrationExecutor(connection).loader.graph.leaf_nodes()


def _entry(plugin_id, **images):
    return {
        "id": plugin_id,
        "name": plugin_id.capitalize(),
        "summary": "Forecasts.",
        "publisher": {"name": "Open Skies"},
        "categories": ["forecasts", "maps"],
        **images,
        "versions": [
            {
                "version": "1.0.0",
                "released_at": "2026-11-01T12:00:00Z",
                "package": {"path": f"packages/{plugin_id}/1.0.0.esplugin", "sha256": "c" * 64, "size": 10},
                "platform": {"frame_protocol": 1, "gateway_context": 1, "hook_api": 1},
                "user_permissions": [
                    {
                        "action": "read",
                        "description": "Open it.",
                        "defaults": {"org_admin": True, "member": True, "viewer": False},
                    }
                ],
            }
        ],
    }


@pytest.mark.django_db(transaction=True)
def test_forward_fills_the_columns_and_drops_images_named_by_bare_path():
    try:
        old_apps = _migrate(BEFORE)
        source = old_apps.get_model("plugins", "MarketSource").objects.create(
            base_url="https://market.example/", name="Example", market_document={"name": "Example"}
        )
        listing_model = old_apps.get_model("plugins", "MarketListing")
        for plugin_id, images in (
            ("old", {"icon": "media/icon.png", "screenshots": ["media/one.png"]}),
            (
                "hashed",
                {
                    "icon": {"path": "media/icon.png", "sha256": ICON_SHA256, "size": 10},
                    "screenshots": [{"path": "media/one.webp", "sha256": SCREENSHOT_SHA256, "size": 20}],
                },
            ),
            ("bare", {}),
        ):
            listing_model.objects.create(
                source=source,
                plugin_identifier=plugin_id,
                name=plugin_id,
                summary="Forecasts.",
                latest_stable_version="1.0.0",
                entry=_entry(plugin_id, **images),
                synced_at=timezone.now(),
            )

        # The listing as it stands after 0015, not the current model: a later migration's column
        # does not exist yet at this point of the history.
        new_listing_model = _migrate(AFTER).get_model("plugins", "MarketListing")

        columns = {
            row[0]: row[1:]
            for row in new_listing_model.objects.values_list(
                "plugin_identifier", "categories", "publisher_name", "icon_sha256", "screenshot_sha256s"
            )
        }
        assert columns == {
            "old": (["forecasts", "maps"], "Open Skies", None, []),
            "hashed": (["forecasts", "maps"], "Open Skies", ICON_SHA256, [SCREENSHOT_SHA256]),
            "bare": (["forecasts", "maps"], "Open Skies", None, []),
        }
        old = new_listing_model.objects.get(plugin_identifier="old").entry
        assert (old["icon"], old["screenshots"]) == (None, [])
        for listing in new_listing_model.objects.all():
            IndexPlugin.model_validate(listing.entry)
    finally:
        _migrate(_leaves())
