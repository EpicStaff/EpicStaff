"""Which newer version of an installed plugin its market source offers.

A plugin installed from a market is bound to that source, and only that source may update it
(`PackageProvenance.check_may_register`). So the offer reads the bound source's listing and
nothing else: a higher version another market lists for the same identifier never shows.

An update is offered when the plugin is installed and in service, bound to a source that still
exists, and that source's listing shows in the store (listed, with a stable version). Of the
listing's stable versions, those newer than the latest approved version (the open upgrade's
target, else the current package; SemVer precedence, build metadata ignored) and not revoked by
the source are candidates, and the highest is offered. An expired index still offers it, marked
`index_expired`, so the page can say why the install will refuse it.
"""

import functools
import operator
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Q
from django.utils import timezone
from epicstaff_plugin.contracts.market import IndexPlugin
from epicstaff_plugin.contracts.versions import is_newer, version_key
from pydantic import ValidationError
from utils.logger import logger

from plugins.lifecycle.open_upgrades import latest_approved_package, open_upgrade_of
from plugins.lifecycle.plugin_actions import OUT_OF_SERVICE_PLUGIN_STATES
from plugins.models import MarketListing, MarketSource, Plugin, PluginUpgrade
from plugins.models.market import store_listing_filter


@dataclass(frozen=True)
class MarketUpdate:
    """The version a plugin's bound source offers as its update."""

    version: str
    released_at: datetime
    index_expired: bool


def market_update_of(plugin: Plugin) -> MarketUpdate | None:
    """The update the plugin's bound source offers now, if any; see `market_updates_for`."""
    return market_updates_for([plugin])[plugin.pk]


def market_updates_for(plugins: Iterable[Plugin]) -> dict[int, MarketUpdate | None]:
    """The update each plugin's bound source offers now, by plugin id.

    Two queries for any number of plugins (the bound sources' listings, then the sources'
    expiry and revocations), none when no plugin may be updated. Each plugin is read with its
    current package selected; its open upgrade comes from `Plugin.objects.with_summary()`'s
    `open_upgrades` prefetch when there, else costs one query per plugin.
    """
    plugins = list(plugins)
    updates: dict[int, MarketUpdate | None] = {plugin.pk: None for plugin in plugins}
    candidates = [plugin for plugin in plugins if _may_be_updated(plugin)]
    if not candidates:
        return updates
    bound_listings = functools.reduce(
        operator.or_,
        (
            Q(source_id=plugin.market_source_id, plugin_identifier=plugin.identifier)
            for plugin in candidates
        ),
    )
    listings = {
        (listing.source_id, listing.plugin_identifier): listing
        for listing in MarketListing.objects.filter(store_listing_filter())
        .filter(bound_listings)
        .only("id", "source_id", "plugin_identifier", "entry")
    }
    if not listings:
        return updates
    sources = MarketSource.objects.only("id", "index_expires_at", "revocations").in_bulk(
        {source_id for source_id, _ in listings}
    )
    now = timezone.now()
    for plugin in candidates:
        listing = listings.get((plugin.market_source_id, plugin.identifier))
        # A source removed between the two queries takes its listings and binding with it.
        source = sources.get(listing.source_id) if listing is not None else None
        if source is None:
            continue
        entry = _readable_entry(listing)
        if entry is None:
            continue
        updates[plugin.pk] = newest_update(entry, source, _latest_approved_version(plugin), now)
    return updates


def update_offered(
    plugin: Plugin, entry: IndexPlugin, source: MarketSource, now: datetime
) -> MarketUpdate | None:
    """The update `source`'s listing `entry` offers `plugin`, for a caller that already read
    the listing and the source (`source.revocations` and `source.index_expires_at`).

    None unless the plugin may be updated and is bound to `source`: another source's listing
    never offers an update. Reads the plugin's open upgrade, one query unless prefetched.
    """
    if not _may_be_updated(plugin) or plugin.market_source_id != source.pk:
        return None
    return newest_update(entry, source, _latest_approved_version(plugin), now)


def newest_update(
    entry: IndexPlugin, source: MarketSource, latest_approved_version: str, now: datetime
) -> MarketUpdate | None:
    """The highest stable version of `entry` newer than `latest_approved_version` that
    `source` has not revoked, if any.

    Reads only `source.revocations` and `source.index_expires_at`, so it runs on an unsaved
    source too.
    """
    offered = max(
        (
            version
            for version in entry.versions
            if version.channel == "stable"
            and is_newer(version.version, latest_approved_version)
            and source.revocation_of(entry.id, version.version) is None
        ),
        key=lambda version: version_key(version.version),
        default=None,
    )
    if offered is None:
        return None
    return MarketUpdate(
        version=offered.version,
        released_at=offered.released_at,
        # The same rule the install refuses an expired index by.
        index_expired=source.index_expires_at is not None and source.index_expires_at <= now,
    )


def _may_be_updated(plugin: Plugin) -> bool:
    return (
        plugin.current_package_id is not None
        and plugin.market_source_id is not None
        and plugin.state not in OUT_OF_SERVICE_PLUGIN_STATES
    )


def _latest_approved_version(plugin: Plugin) -> str:
    return latest_approved_package(plugin, _open_upgrade(plugin)).version


def _open_upgrade(plugin: Plugin) -> PluginUpgrade | None:
    prefetched = getattr(plugin, "open_upgrades", None)
    if prefetched is None:
        return open_upgrade_of(plugin)
    return prefetched[0] if prefetched else None


def _readable_entry(listing: MarketListing) -> IndexPlugin | None:
    try:
        return IndexPlugin.model_validate(listing.entry)
    except ValidationError:
        # Stored by an earlier sync, but this EpicStaff now reads the protocol more strictly;
        # the install refuses it the same way, and the next sync leaves it out.
        logger.warning(
            "The stored listing of {plugin} from market source {source_id} no longer reads as "
            "this EpicStaff's market protocol; no update is offered until the source syncs",
            plugin=listing.plugin_identifier,
            source_id=listing.source_id,
        )
        return None
