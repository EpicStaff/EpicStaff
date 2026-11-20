"""Which newer version of an installed plugin its market source offers.

A plugin installed from a market is bound to that source, and only that source may update it
(`PackageProvenance.check_may_register`). So the offer reads the bound source's listing and
nothing else: a higher version another market lists for the same identifier never shows.

An update is offered when the plugin is installed and in service, bound to a source that still
exists, and that source's listing shows in the store (listed, with a stable version). Of the
listing's stable versions, those newer than the latest approved version (the open upgrade's
target, else the current package; SemVer precedence, build metadata ignored) and not revoked by
the source are candidates, and the highest is offered. An expired index still offers it, marked
`index_expired`, so the page can say why the install will refuse it. The offer also says the
source's update policy, and the plugin's automatic update attempt when it is about the offered
version (held for review, or failed), and whether a sync installs it by itself
(`will_install_automatically`): the one rule `AutomaticMarketUpdates` picks plugins by.
"""

import dataclasses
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
from plugins.models import (
    MarketListing,
    MarketSource,
    MarketUpdatePolicy,
    Plugin,
    PluginAutomaticUpdateAttempt,
    PluginState,
    PluginUpgrade,
    ReviewState,
)
from plugins.models.installed_from_market import same_version
from plugins.models.market import store_listing_filter


@dataclass(frozen=True)
class MarketUpdate:
    """The version a plugin's bound source offers as its update.

    `policy`, `automatic` and `will_install_automatically` are filled by `market_updates_for`
    only: the source's update policy, the plugin's automatic update attempt when it concerns
    this version, and whether a sync of the source installs it by itself
    (`_installs_automatically`).
    """

    version: str
    released_at: datetime
    index_expired: bool
    policy: str = MarketUpdatePolicy.MANUAL
    automatic: PluginAutomaticUpdateAttempt | None = None
    will_install_automatically: bool = False


def market_update_of(plugin: Plugin) -> MarketUpdate | None:
    """The update the plugin's bound source offers now, if any; see `market_updates_for`."""
    return market_updates_for([plugin])[plugin.pk]


def market_updates_for(plugins: Iterable[Plugin]) -> dict[int, MarketUpdate | None]:
    """The update each plugin's bound source offers now, by plugin id.

    Four queries for any number of plugins (the bound sources' listings, the sources' expiry,
    revocations and update policy, the automatic update attempts of the plugins offered an
    update, then the versions earlier automatic upgrades of them went to), none when no plugin
    may be updated. Each plugin is read with its current package selected; its open upgrade
    and pending package come from `Plugin.objects.with_summary()`'s `open_upgrades` and
    `pending_packages` prefetches when there, else cost a query per plugin.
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
    sources = MarketSource.objects.only(
        "id", "index_expires_at", "revocations", "update_policy"
    ).in_bulk({source_id for source_id, _ in listings})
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
        update = newest_update(entry, source, _latest_approved_version(plugin), now)
        if update is not None:
            updates[plugin.pk] = dataclasses.replace(update, policy=source.update_policy)
    return _with_automatic_facts(candidates, updates)


def market_update_from_listing(
    plugin: Plugin, entry: IndexPlugin, source: MarketSource, now: datetime
) -> MarketUpdate | None:
    """`market_update_of`, for a caller that already read the bound listing's entry and its
    source (`revocations`, `index_expires_at` and `update_policy`): `update_offered` with the
    policy and automatic facts filled, in two queries when an update is offered, none
    otherwise."""
    update = update_offered(plugin, entry, source, now)
    if update is None:
        return None
    update = dataclasses.replace(update, policy=source.update_policy)
    return _with_automatic_facts([plugin], {plugin.pk: update})[plugin.pk]


def _with_automatic_facts(
    candidates: list[Plugin], updates: dict[int, MarketUpdate | None]
) -> dict[int, MarketUpdate | None]:
    """Fill `automatic` and `will_install_automatically` on the offered `updates`: the
    plugins' automatic update attempts, then the versions earlier automatic upgrades went to;
    two queries, none when nothing is offered."""
    offered = [plugin_id for plugin_id, update in updates.items() if update is not None]
    if not offered:
        return updates
    for attempt in PluginAutomaticUpdateAttempt.objects.filter(plugin_id__in=offered):
        update = updates[attempt.plugin_id]
        if attempt.concerns(update.version):
            updates[attempt.plugin_id] = dataclasses.replace(update, automatic=attempt)
    upgraded_to: dict[int, list[str]] = {}
    for plugin_id, version in PluginUpgrade.objects.filter(
        plugin_id__in=offered, automatic=True
    ).values_list("plugin_id", "to_version"):
        upgraded_to.setdefault(plugin_id, []).append(version)
    for plugin in candidates:
        update = updates[plugin.pk]
        if update is not None and _installs_automatically(
            plugin, update, upgraded_to.get(plugin.pk, [])
        ):
            updates[plugin.pk] = dataclasses.replace(update, will_install_automatically=True)
    return updates


def _installs_automatically(plugin: Plugin, update: MarketUpdate, upgraded_to: list[str]) -> bool:
    """Whether a sync of the plugin's bound source installs `update` by itself, unless the
    release turns out to need a review (`AUTOMATIC_UPDATE_BLOCKERS`, judged on the package).

    The source's policy is `automatic` and its index is current; the plugin runs, with no
    upgrade open (a failed one included) and no package waiting for review; no automatic
    update of this version was held or failed (`update.automatic`); and no automatic upgrade
    ever went to it, whatever its end (a person cancelling it included). `update` is
    already a version the source offers: stable, newer and not revoked.
    """
    return (
        update.policy == MarketUpdatePolicy.AUTOMATIC
        and not update.index_expired
        and plugin.state == PluginState.RUNNING
        and _open_upgrade(plugin) is None
        and not _has_pending_package(plugin)
        and update.automatic is None
        and not any(same_version(version, update.version) for version in upgraded_to)
    )


def _has_pending_package(plugin: Plugin) -> bool:
    prefetched = getattr(plugin, "pending_packages", None)
    if prefetched is None:
        return plugin.packages.filter(review_state=ReviewState.PENDING).exists()
    return bool(prefetched)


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
        index_expired=source.index_expired(now),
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
