"""What an installed plugin's bound market source says about it now: whether the market still
lists it, and whether it deprecated the version the plugin runs.

Read from the bound source's stored listing at request time, never copied onto the plugin as
revocations are (`market_revocation_notices`): a deprecation is advice, so it goes with the
listing, and removing the source drops it. Only the bound source counts, listed or not: another
market's listing of the same identifier never shows.
"""

import functools
import operator
from collections.abc import Iterable
from dataclasses import dataclass

from django.db.models import Q
from epicstaff_plugin.contracts.market import IndexPlugin
from pydantic import ValidationError
from utils.logger import logger

from plugins.models import MarketListing, Plugin


@dataclass(frozen=True)
class MarketDeprecation:
    """The market deprecated `version`, the version the plugin runs. `message` is the market's
    plain text; show it as text."""

    version: str
    message: str
    market_name: str


@dataclass(frozen=True)
class BoundListingNotice:
    """The plugin's bound listing: `listed` as the market says, and its deprecation of the
    running version, if any."""

    listed: bool
    deprecation: MarketDeprecation | None


def bound_listing_notices_for(plugins: Iterable[Plugin]) -> dict[int, BoundListingNotice | None]:
    """The bound listing's notice for each plugin, by plugin id; None for a plugin with no
    approved version, from an upload, whose source was removed, or that its source no longer
    lists at all.

    One query for any number of plugins, none when no plugin is installed from a source. Each
    plugin comes with its current package. A stored entry this EpicStaff no longer reads gives
    `listed` without a deprecation (logged; the next sync replaces it).
    """
    plugins = list(plugins)
    notices: dict[int, BoundListingNotice | None] = {plugin.pk: None for plugin in plugins}
    bound = [
        plugin
        for plugin in plugins
        if plugin.current_package_id is not None and plugin.market_source_id is not None
    ]
    if not bound:
        return notices
    listings = {
        (listing.source_id, listing.plugin_identifier): listing
        for listing in MarketListing.objects.filter(
            functools.reduce(
                operator.or_,
                (
                    Q(source_id=plugin.market_source_id, plugin_identifier=plugin.identifier)
                    for plugin in bound
                ),
            )
        )
        .select_related("source")
        .only("id", "source_id", "plugin_identifier", "listed", "entry", "source__name")
    }
    for plugin in bound:
        listing = listings.get((plugin.market_source_id, plugin.identifier))
        if listing is not None:
            notices[plugin.pk] = BoundListingNotice(
                listed=listing.listed,
                deprecation=_deprecation_of(listing, plugin.current_package.version),
            )
    return notices


def _deprecation_of(listing: MarketListing, version: str) -> MarketDeprecation | None:
    try:
        entry = IndexPlugin.model_validate(listing.entry)
    except ValidationError:
        logger.warning(
            "The stored listing of {plugin} from market source {source_id} no longer reads as "
            "this EpicStaff's market protocol; its deprecations show once the source syncs",
            plugin=listing.plugin_identifier,
            source_id=listing.source_id,
        )
        return None
    published = entry.find_version(version)
    if published is None or published.deprecated is None:
        return None
    return MarketDeprecation(
        version=version, message=published.deprecated.message, market_name=listing.source.name
    )
