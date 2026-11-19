"""The Store as people browse it: the listings, the filters they can pick and a plugin's page.

Read only from what the sources' last good syncs stored, so it answers while a market is down,
and never reaches a market. The catalogue is deployment-wide; the only per-organization fact is
whether the active organization has added a plugin, computed for that organization alone.
"""

from collections import Counter
from dataclasses import dataclass

from django.db.models import BooleanField, Count, Value
from django.db.models.functions import Lower
from django.utils import timezone
from epicstaff_plugin.contracts.market import MEDIA_KINDS, IndexPlugin, IndexVersion, MediaReference
from epicstaff_plugin.contracts.versions import version_key
from pydantic import ValidationError
from utils.logger import logger

from plugins.exceptions import MarketListingNotFoundError
from plugins.market.market_updates import MarketUpdate, update_offered
from plugins.models import MarketListing, MarketMedia, MarketSource, Plugin
from plugins.models.market import MarketListingQuerySet, store_listing_filter


@dataclass(frozen=True)
class StoreFilters:
    """What a person narrows the Store to; None (or empty text) narrows nothing.

    `installed`: installed here from the listing's own source. `in_my_org`: in the active
    organization's Apps list, installed from the listing's own source.
    """

    text: str = ""
    source_id: int | None = None
    category: str | None = None
    installed: bool | None = None
    in_my_org: bool | None = None


@dataclass(frozen=True)
class StoreRelease:
    """A stable version of a listed plugin, and the source's revocation of it, if any."""

    entry: IndexVersion
    revocation: dict | None

    @property
    def revoked(self) -> bool:
        return self.revocation is not None


@dataclass(frozen=True)
class StorePluginPage:
    """A plugin's page: its listing row, its index entry, and what the page shows of them.

    `releases` are the stable versions, newest first. `installable` is the newest of them the
    source has not revoked; `release` is that one, else the newest (then revoked).
    `icon` and `screenshots` are the plugin's images that may be shown: stored, and of a
    format their kind allows (an image shared with another listing was checked under that
    listing's kind).
    `update` is the version this source offers as the update of the plugin installed from it,
    when the page was asked to offer one.
    """

    listing: MarketListing
    plugin: IndexPlugin
    releases: tuple[StoreRelease, ...]
    installable: StoreRelease | None
    release: StoreRelease
    icon: MediaReference | None
    screenshots: tuple[MediaReference, ...]
    update: MarketUpdate | None


class StoreCatalogue:
    """Build the Store's list, its filters and a plugin's page, for one organization or none."""

    def listings(self, filters: StoreFilters, org_id: int | None) -> MarketListingQuerySet:
        """The store listings `filters` keeps, by name, with what a row of the list shows.

        Each comes with the installed plugin's facts (`store_listings`), `in_organization`
        for `org_id` (None without an organization) and `icon_ready`, all in one query per
        page. `filters.in_my_org` needs `org_id`.
        """
        listings = _with_organization_status(
            MarketListing.objects.store_listings(), org_id
        ).with_icon_ready()
        if filters.text:
            listings = listings.matching(filters.text)
        if filters.source_id is not None:
            listings = listings.from_source(filters.source_id)
        if filters.category:
            listings = listings.in_category(filters.category)
        if filters.installed is not None:
            listings = listings.bound_installed(filters.installed)
        if filters.in_my_org is not None:
            listings = listings.filter(in_organization=filters.in_my_org)
        return listings

    def facets(self) -> dict[str, list[dict]]:
        """The sources and categories the Store can be narrowed to, each with how many store
        listings it has; sources by name, categories by slug. Two queries."""
        sources = list(
            MarketSource.objects.annotate(
                listing_count=Count("listings", filter=store_listing_filter("listings__"))
            )
            .filter(listing_count__gt=0)
            .order_by(Lower("name"), "id")
            .values("id", "name", "listing_count")
        )
        # Counted here rather than in SQL: a store holds thousands of listings at most, each
        # with at most five categories.
        categories = Counter(
            slug
            for listing_categories in MarketListing.objects.filter(
                store_listing_filter()
            ).values_list("categories", flat=True)
            for slug in listing_categories
        )
        return {
            "sources": sources,
            "categories": [
                {"slug": slug, "listing_count": count} for slug, count in sorted(categories.items())
            ],
        }

    def plugin_page(
        self,
        source_id: int,
        plugin_identifier: str,
        org_id: int | None,
        offer_update: bool = False,
    ) -> StorePluginPage:
        """The page of a plugin the source's store listing offers, for organization `org_id`
        (None: no organization, and `in_organization` is None).

        With `offer_update` (only a SuperAdmin may update), `update` is what the update rule
        (`market_updates.update_offered`) offers, from this listing and source, for the plugin
        installed and bound to this source; None when it is not installed, is bound to another
        source or to none, or nothing newer is offered.

        Raises:
            MarketListingNotFoundError: The source does not exist, or its listing does not offer
                the plugin (not listed, unlisted or no stable version), or the stored entry no
                longer reads as this EpicStaff's market protocol (logged; the next sync fixes it).
        """
        listing = (
            _with_organization_status(MarketListing.objects.store_listings(), org_id)
            .defer(None)
            .defer("source__skipped_entries")
            .filter(source_id=source_id, plugin_identifier=plugin_identifier)
            .first()
        )
        if listing is None:
            raise MarketListingNotFoundError()
        try:
            plugin = IndexPlugin.model_validate(listing.entry)
        except ValidationError as error:
            logger.warning(
                "Market source {}: the stored entry of {} no longer reads ({} problems); the "
                "next sync replaces it",
                source_id,
                plugin_identifier,
                error.error_count(),
            )
            raise MarketListingNotFoundError() from None
        releases = tuple(
            StoreRelease(entry, listing.source.revocation_of(plugin.id, entry.version))
            for entry in sorted(
                (entry for entry in plugin.versions if entry.channel == "stable"),
                key=lambda entry: version_key(entry.version),
                reverse=True,
            )
        )
        installable = next((release for release in releases if not release.revoked), None)
        stored = _stored_media_types(plugin)
        return StorePluginPage(
            listing=listing,
            plugin=plugin,
            releases=releases,
            installable=installable,
            release=installable or releases[0],
            icon=plugin.icon if plugin.icon and _shown("icon", plugin.icon, stored) else None,
            screenshots=tuple(
                screenshot
                for screenshot in plugin.screenshots
                if _shown("screenshot", screenshot, stored)
            ),
            update=_bound_update(listing.source, plugin) if offer_update else None,
        )


def _with_organization_status(
    listings: MarketListingQuerySet, org_id: int | None
) -> MarketListingQuerySet:
    if org_id is None:
        return listings.annotate(in_organization=Value(None, output_field=BooleanField(null=True)))
    return listings.with_organization_status(org_id)


def _bound_update(source: MarketSource, entry: IndexPlugin) -> MarketUpdate | None:
    """What the source's listing, already read, offers the plugin with its id; the rule offers
    nothing unless the plugin is bound to this source."""
    plugin = (
        Plugin.objects.select_related("current_package")
        .defer("current_package__icon_bytes")
        .filter(identifier=entry.id, current_package__isnull=False)
        .first()
    )
    if plugin is None:
        return None
    return update_offered(plugin, entry, source, timezone.now())


def _stored_media_types(plugin: IndexPlugin) -> dict[str, str]:
    """The media type of each of the plugin's images that is stored, by hash."""
    named = [screenshot.sha256 for screenshot in plugin.screenshots]
    if plugin.icon is not None:
        named.append(plugin.icon.sha256)
    if not named:
        return {}
    return dict(MarketMedia.objects.filter(sha256__in=named).values_list("sha256", "media_type"))


def _shown(kind: str, reference: MediaReference, stored: dict[str, str]) -> bool:
    return stored.get(reference.sha256) in MEDIA_KINDS[kind].media_types.values()
