"""The Store as people browse it: the listings, the filters they can pick and a plugin's page.

Read only from what the sources' last good syncs stored, so it answers while a market is down,
and never reaches a market. The catalogue is deployment-wide; the only per-organization facts
are the active organization's own status of each plugin and, on a page, what the caller may do
about it there (`access.organization_plugin_state`), computed for that organization alone.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from django.db.models import BooleanField, Count, Value
from django.db.models.functions import Lower
from django.utils import timezone
from epicstaff_plugin.contracts.market import MEDIA_KINDS, IndexPlugin, IndexVersion, MediaReference
from epicstaff_plugin.contracts.versions import version_key
from pydantic import ValidationError
from rbac.access.resolver import PermissionResolver
from utils.logger import logger

from plugins.access.organization_plugin_state import (
    OrganizationPluginState,
    OrganizationPluginStateReader,
    OrganizationStatus,
    is_bound_to,
)
from plugins.exceptions import MarketListingNotFoundError
from plugins.market.market_updates import MarketUpdate, market_update_from_listing
from plugins.models import (
    MarketListing,
    MarketMedia,
    MarketSource,
    Plugin,
    PluginPackage,
    ReviewState,
)
from plugins.models.market import MarketListingQuerySet, store_listing_filter
from plugins.packages.package_provenance import InstallBlocker, market_install_blocker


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
    """A version of a listed plugin on a channel its source offers, and the source's revocation
    of it, if any."""

    entry: IndexVersion
    revocation: dict | None

    @property
    def revoked(self) -> bool:
        return self.revocation is not None

    @property
    def deprecated(self) -> bool:
        return self.entry.deprecated is not None

    @property
    def channel(self) -> str:
        return self.entry.channel


@dataclass(frozen=True)
class OfferedVersion:
    """The version a Store row offers to install (`StoreCatalogue.decorate_page`)."""

    version: str
    channel: str
    revoked: bool
    deprecated: bool


@dataclass(frozen=True)
class StorePluginPage:
    """A plugin's page: its listing row, its index entry, and what the page shows of them.

    `releases` are the versions on the channels the source offers (`offered_channels`), newest
    first. `installable` is the default install target: the newest of them the source has not
    revoked and the market has not deprecated, else the newest not revoked (a deprecated version
    stays installable by choosing it). `release` is that one, else the newest (then revoked).
    `icon` and `screenshots` are the plugin's images that may be shown: stored, and of a
    format their kind allows (an image shared with another listing was checked under that
    listing's kind).
    `update` is the version this source offers as the update of the plugin installed from it,
    when the page was asked to offer one. `organization_status` and `organization` are the
    plugin in the active organization (None without one; `organization` None too on a listing
    of a source the plugin is not bound to). `install_blocker` is why this listing cannot
    install its plugin, computed only for a SuperAdmin.
    """

    listing: MarketListing
    plugin: IndexPlugin
    releases: tuple[StoreRelease, ...]
    installable: StoreRelease | None
    release: StoreRelease
    icon: MediaReference | None
    screenshots: tuple[MediaReference, ...]
    update: MarketUpdate | None
    organization_status: OrganizationStatus | None
    organization: OrganizationPluginState | None
    install_blocker: InstallBlocker | None


class StoreCatalogue:
    """Build the Store's list, its filters and a plugin's page, for one organization or none.

    Args:
        reader: Reads the plugins' state in the organization.
    """

    def __init__(self, reader: OrganizationPluginStateReader | None = None):
        self._reader = reader or OrganizationPluginStateReader()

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

    def decorate_page(self, listings: list, org_id: int | None, *, offer_install: bool) -> None:
        """Set `organization_status`, `install_blocker` and `offered` on each of a page of
        `listings` rows, and drop the rows that offer no version any more.

        `offered` is the row's default install target, by the rule of a plugin's page
        (`_default_install_target`), so the row installs what the page would. A row offers none
        when its listing was replaced or removed by a sync after the page was read; it is left
        out of `listings` (changed in place), and the next request shows the store as it is.
        `install_blocker` is computed only with `offer_install` (a SuperAdmin), else None. A
        fixed number of queries whatever the page holds: the organization's statuses
        (`OrganizationPluginStateReader.statuses_for_listings`), the rows' versions and their
        sources' revocations, and, for a SuperAdmin, the plugins and pending packages of the
        page's identifiers.
        """
        statuses = self._reader.statuses_for_listings(listings, org_id)
        blockers = _install_blockers(listings) if offer_install else {}
        offered = _offered_versions(listings)
        for listing in listings:
            key = (listing.source_id, listing.plugin_identifier)
            listing.organization_status = statuses[key]
            listing.install_blocker = blockers.get(key)
            listing.offered = offered[listing.pk]
        listings[:] = [listing for listing in listings if listing.offered is not None]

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
        *,
        superadmin_offers: bool = False,
        actor=None,
    ) -> StorePluginPage:
        """The page of a plugin the source's store listing offers, for organization `org_id`
        (None: no organization) and `actor`, already resolved as able to act in it. The
        caller's permissions are resolved only for a page that shows the organization's block.

        With `superadmin_offers` (only a SuperAdmin installs or updates), `update` is what the
        update rule offers from this listing and source for the plugin installed and bound to
        this source (None when it is not installed, is bound elsewhere or to nothing, or
        nothing newer is offered), and `install_blocker` says why the listing cannot install
        the plugin. The organization's block reads the same update, never the listing again.

        Raises:
            MarketListingNotFoundError: The source does not exist, or its listing does not offer
                the plugin (not listed, unlisted or no version on the source's channels), or the
                stored entry no longer reads as this EpicStaff's market protocol (logged; the next
                sync fixes it).
        """
        listing = (
            MarketListing.objects.store_listings()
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
        channels = listing.source.offered_channels()
        releases = tuple(
            StoreRelease(entry, listing.source.revocation_of(plugin.id, entry.version))
            for entry in sorted(
                (entry for entry in plugin.versions if entry.channel in channels),
                key=lambda entry: version_key(entry.version),
                reverse=True,
            )
        )
        installable = _default_install_target(releases)
        stored = _stored_media_types(plugin)
        bound = _bound_plugin(listing)
        update = (
            market_update_from_listing(bound, plugin, listing.source, timezone.now())
            if bound is not None and (org_id is not None or superadmin_offers)
            else None
        )
        organization = (
            self._reader.for_plugin(
                bound,
                org_id,
                actor,
                PermissionResolver().resolve(actor, org_id),
                market_update=update,
            )
            if org_id is not None and bound is not None
            else None
        )
        if org_id is None:
            organization_status = None
        elif organization is not None:
            organization_status = organization.status
        else:
            organization_status = OrganizationStatus.UNAVAILABLE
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
            update=update if superadmin_offers else None,
            organization_status=organization_status,
            organization=organization,
            install_blocker=(
                _install_blockers([listing]).get((source_id, plugin_identifier))
                if superadmin_offers
                else None
            ),
        )


class _InstallCandidate(Protocol):
    @property
    def revoked(self) -> bool: ...

    @property
    def deprecated(self) -> bool: ...


def _default_install_target[Candidate: _InstallCandidate](
    candidates: Sequence[Candidate],
) -> Candidate | None:
    """Of `candidates` (newest first), the newest neither revoked nor deprecated, else the
    newest not revoked; None when every one is revoked. A deprecated version stays installable
    by choosing it."""
    not_revoked = [candidate for candidate in candidates if not candidate.revoked]
    return next((candidate for candidate in not_revoked if not candidate.deprecated), None) or next(
        iter(not_revoked), None
    )


def _offered_versions(listings: list) -> dict[int, OfferedVersion | None]:
    """Each row's default install target on its source's offered channels, by listing id, else
    its newest offered version (all revoked), as a page's `release`. Two queries for any number
    of rows: their stored versions and their sources' revocations; none for no row.

    Read from the stored entry's versions without validating them again: the sync stored them
    validated, and the install validates the entry it installs from. A version this EpicStaff
    cannot read (no SemVer `version`, written by an older or newer EpicStaff) is skipped, never
    a failure of the whole list; a row left with none offers none.
    """
    if not listings:
        return {}
    versions = dict(
        MarketListing.objects.filter(pk__in=[listing.pk for listing in listings]).values_list(
            "pk", "entry__versions"
        )
    )
    revocations = MarketSource.objects.only("id", "revocations").in_bulk(
        {listing.source_id for listing in listings}
    )
    offered: dict[int, OfferedVersion | None] = {}
    for listing in listings:
        channels = listing.source.offered_channels()
        source = revocations.get(listing.source_id)
        candidates = sorted(
            (
                OfferedVersion(
                    version=version["version"],
                    channel=version.get("channel", "stable"),
                    revoked=source is not None
                    and source.revocation_of(listing.plugin_identifier, version["version"])
                    is not None,
                    deprecated=version.get("deprecated") is not None,
                )
                for version in versions.get(listing.pk) or []
                if _readable_version(version) and version.get("channel", "stable") in channels
            ),
            key=lambda candidate: version_key(candidate.version),
            reverse=True,
        )
        offered[listing.pk] = _default_install_target(candidates) or next(iter(candidates), None)
    return offered


def _readable_version(version) -> bool:
    if not isinstance(version, dict) or not isinstance(version.get("version"), str):
        return False
    try:
        version_key(version["version"])
    except ValueError:
        return False
    return True


def _with_organization_status(
    listings: MarketListingQuerySet, org_id: int | None
) -> MarketListingQuerySet:
    if org_id is None:
        return listings.annotate(in_organization=Value(None, output_field=BooleanField(null=True)))
    return listings.with_organization_status(org_id)


def _bound_plugin(listing: MarketListing) -> Plugin | None:
    """The plugin with the listing's identifier, when it is installed from the listing's source
    (`listing.installed_*`, already read, decides whether to look), with its upgrade facts and
    manifest."""
    if listing.installed_version is None or listing.installed_market_source_id != listing.source_id:
        return None
    plugin = (
        Plugin.objects.with_upgrade_facts(with_manifest=True)
        .filter(identifier=listing.plugin_identifier)
        .first()
    )
    return plugin if is_bound_to(plugin, listing.source_id) else None


def _install_blockers(listings: list) -> dict[tuple[int, str], InstallBlocker | None]:
    """Why each listing cannot install its plugin here, by (source id, plugin identifier); the
    binding rule (`market_install_blocker`), in two queries for any number of listings: the
    plugins of their identifiers and the packages of them waiting for review, each with its
    market source's name."""
    identifiers = {listing.plugin_identifier for listing in listings}
    if not identifiers:
        return {}
    plugins = {
        plugin.identifier: plugin
        for plugin in Plugin.objects.filter(identifier__in=identifiers)
        .select_related("market_source")
        .only(
            "id",
            "identifier",
            "current_package",
            "market_source",
            "market_source_url",
            "market_source__name",
        )
    }
    pending = {
        package.plugin.identifier: package
        for package in PluginPackage.objects.filter(
            plugin__identifier__in=identifiers, review_state=ReviewState.PENDING
        )
        .select_related("plugin", "market_source")
        .only(
            "id",
            "plugin",
            "market_source",
            "market_source_url",
            "plugin__identifier",
            "market_source__name",
        )
    }
    return {
        (listing.source_id, listing.plugin_identifier): market_install_blocker(
            plugins.get(listing.plugin_identifier),
            pending.get(listing.plugin_identifier),
            listing.source_id,
        )
        for listing in listings
    }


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
