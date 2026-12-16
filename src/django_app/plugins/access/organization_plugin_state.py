"""What a plugin is in one organization, and what the caller may do about it there.

The read model behind the Store's per-organization status and its buttons. The org endpoints
(`views/organization_plugins.py`) refuse with the same rules this module offers actions by, so
a button the page shows is one the endpoint accepts, as `allowed_grant_actions` drives the
SuperAdmin's grant list.

Only the active organization's grant and the caller's own request are ever read.

The status, first match wins (computed for the plugin bound to the listing's source; any other
listing of the same identifier is `unavailable`):

- `available`: no grant in the organization, and the plugin is running;
- `unavailable`: no grant, and the plugin has no approved version or is not running;
- `suspended`: the grant is suspended (any cause) or its data is being deleted;
- `revoked`: the grant is in use and the plugin's bound source revoked the version it runs;
- `update_pending`: the grant is in use, and it or the plugin is being upgraded, or the bound
  source offers a newer version;
- `added`: the grant is in use otherwise (being installed and failed to install included: the
  grant's own state says which).
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from django.utils import timezone
from rbac.access.effective import EffectivePermissions

from plugins.access.declared_access import package_declared_access_bits
from plugins.access.plugin_management import can_manage_plugins
from plugins.lifecycle.grant_actions import (
    SUSPENDABLE_GRANT_STATES,
    GrantAction,
    allowed_grant_actions,
)
from plugins.lifecycle.open_upgrades import open_upgrade_of
from plugins.market.market_revocation_notices import revocation_notices_for
from plugins.market.market_updates import MarketUpdate, market_updates_for
from plugins.models import (
    GrantState,
    Plugin,
    PluginGrant,
    PluginPackage,
    PluginRequest,
    PluginState,
    PluginUpgrade,
    SuspensionCause,
)
from plugins.plugin_requests.plugin_request_notifier import (
    PluginRequestNotifier,
    default_request_notifier,
)
from plugins.plugin_requests.request_rules import REQUEST_COOLDOWN, request_recipients


class OrganizationStatus(StrEnum):
    UNAVAILABLE = "unavailable"
    AVAILABLE = "available"
    ADDED = "added"
    UPDATE_PENDING = "update_pending"
    REVOKED = "revoked"
    SUSPENDED = "suspended"


class OrganizationAction(StrEnum):
    """What the caller may do now, in the order the page offers it."""

    ADD = "add"
    RESUME = "resume"
    REMOVE = "remove"
    REQUEST = "request"


class AddBlockedCode(StrEnum):
    ACCESS_EXCEEDS_ROLE = "access_exceeds_role"


class PendingReason(StrEnum):
    """Why a version is pending: a plugin-wide upgrade or this organization's upgrade step is
    running (`upgrading`) or failed (`upgrade_failed`); the bound source offers a newer version
    that its next sync installs by itself (`installs_automatically`), or that waits for a
    Superadmin to take it (`awaiting_superadmin`)."""

    UPGRADING = "upgrading"
    UPGRADE_FAILED = "upgrade_failed"
    INSTALLS_AUTOMATICALLY = "installs_automatically"
    AWAITING_SUPERADMIN = "awaiting_superadmin"


class RequestBlockedCode(StrEnum):
    EMAIL_UNAVAILABLE = "email_unavailable"
    NO_RECIPIENT = "no_recipient"


# A grant in these states gives the organization the plugin, or is on its way to.
GRANT_IN_USE_STATES = SUSPENDABLE_GRANT_STATES
UPGRADING_GRANT_STATES = frozenset({GrantState.UPGRADING, GrantState.UPGRADE_FAILED})
SUSPENDED_GRANT_STATES = frozenset({GrantState.SUSPENDED, GrantState.PURGING})
# Someone acting in the organization may resume only what someone acting there suspended.
ORGANIZATION_RESUMABLE_CAUSES = frozenset({SuspensionCause.ORGANIZATION})


@dataclass(frozen=True)
class GrantFacts:
    state: str
    suspension_cause: str | None
    suspended_at: datetime | None
    purge_after: datetime | None


@dataclass(frozen=True)
class RequestFacts:
    """The caller's own last request for the plugin in the organization."""

    requested_at: datetime
    next_request_at: datetime
    notified: bool


@dataclass(frozen=True)
class AddBlocked:
    """The caller may add plugins, but this one declares access their role lacks."""

    code: AddBlockedCode
    resource_types: tuple[str, ...]


@dataclass(frozen=True)
class RevocationFacts:
    reason: str
    replacement_version: str | None


@dataclass(frozen=True)
class OrganizationPluginState:
    """A plugin in the active organization, as the caller sees it.

    `installed_release_package` is the plugin's approved package (with its manifest), what
    adding it gives the organization; None without one. `request_blocked` is set only for a
    caller who could request the plugin.
    """

    plugin_identifier: str
    status: OrganizationStatus
    actions: tuple[OrganizationAction, ...]
    add_blocked: AddBlocked | None
    grant: GrantFacts | None
    pending_version: str | None
    pending_reason: PendingReason | None
    revocation: RevocationFacts | None
    installed_release_package: PluginPackage | None
    request: RequestFacts | None
    request_blocked: RequestBlockedCode | None


def exceeded_resource_types(
    effective: EffectivePermissions, declared_bits: Mapping[str, int]
) -> tuple[str, ...]:
    """The resource types on which the plugin declares access the caller's role lacks, by
    name; empty when the escalation ceiling (`assert_within_ceiling`) lets the caller grant
    it. A SuperAdmin lacks nothing."""
    return tuple(
        sorted(
            resource_type
            for resource_type, bits in declared_bits.items()
            if not effective.covers({resource_type: bits})
        )
    )


def organization_status(
    *, plugin_state: str | None, grant_state: str | None, revoked: bool, update_pending: bool
) -> OrganizationStatus:
    """The status of a plugin in an organization; see the module's table.

    `plugin_state` None: no plugin of the identifier has an approved version (bound to the
    listing, when the status is for a listing).
    """
    if grant_state is None:
        if plugin_state == PluginState.RUNNING:
            return OrganizationStatus.AVAILABLE
        return OrganizationStatus.UNAVAILABLE
    if grant_state in SUSPENDED_GRANT_STATES:
        return OrganizationStatus.SUSPENDED
    if revoked:
        return OrganizationStatus.REVOKED
    if update_pending:
        return OrganizationStatus.UPDATE_PENDING
    return OrganizationStatus.ADDED


def is_bound_to(plugin: Plugin | None, source_id: int) -> bool:
    """Whether `plugin` has an approved version installed from market source `source_id`: the
    only listing whose page offers the organization's actions."""
    return (
        plugin is not None
        and plugin.current_package_id is not None
        and plugin.market_source_id == source_id
    )


def _update_pending(
    grant_state: str | None, upgrade: PluginUpgrade | None, update: MarketUpdate | None
) -> bool:
    return grant_state in UPGRADING_GRANT_STATES or upgrade is not None or update is not None


def _pending(
    plugin: Plugin,
    grant_state: str | None,
    upgrade: PluginUpgrade | None,
    update: MarketUpdate | None,
) -> tuple[str | None, PendingReason | None]:
    """The version the plugin is moving to in the organization and why, first match wins: the
    running version the organization's own upgrade step failed to bring it to; the open
    plugin-wide upgrade's (running, or failed); the running version an upgrading grant is being
    brought to; the one the bound source offers (installed by its next sync, or waiting for a
    Superadmin). Nothing while the grant is suspended: nothing reaches the organization then."""
    if grant_state in SUSPENDED_GRANT_STATES:
        return None, None
    if grant_state == GrantState.UPGRADE_FAILED:
        return plugin.current_package.version, PendingReason.UPGRADE_FAILED
    if upgrade is not None:
        reason = PendingReason.UPGRADE_FAILED if upgrade.failed_at else PendingReason.UPGRADING
        return upgrade.to_package.version, reason
    if grant_state == GrantState.UPGRADING:
        return plugin.current_package.version, PendingReason.UPGRADING
    if update is None:
        return None, None
    if update.will_install_automatically:
        return update.version, PendingReason.INSTALLS_AUTOMATICALLY
    return update.version, PendingReason.AWAITING_SUPERADMIN


def _open_upgrade(plugin: Plugin) -> PluginUpgrade | None:
    prefetched = getattr(plugin, "open_upgrades", None)
    if prefetched is None:
        return open_upgrade_of(plugin)
    return prefetched[0] if prefetched else None


class OrganizationPluginStateReader:
    """Read the per-organization state of plugins, for a page or for a list of listings.

    Args:
        notifier: Whether a request can reach anyone (`request_blocked`); pass the one the
            request endpoint uses, so the two never disagree.
        clock: What the request cooldown is judged against.
    """

    def __init__(self, notifier: PluginRequestNotifier | None = None, clock=timezone.now):
        self._notifier = notifier or default_request_notifier()
        self._clock = clock

    def for_plugin(
        self,
        plugin: Plugin,
        org_id: int,
        actor,
        effective: EffectivePermissions,
        *,
        market_update: MarketUpdate | None,
    ) -> OrganizationPluginState:
        """The whole state of `plugin` in organization `org_id` for `actor`, whose permissions
        there are `effective` (resolved once per request by the caller).

        `plugin` comes from `Plugin.objects.with_upgrade_facts(with_manifest=True)`;
        `market_update` is what its bound source offers (`market_update_of`, or
        `market_update_from_listing` when the caller holds the listing). A fixed number of
        queries: the organization's grant, the revocation notice, and for someone who may
        request it their own request and, while it is available, whether anyone can receive
        one.
        """
        grant = (
            PluginGrant.objects.only(
                "id",
                "plugin_id",
                "org_id",
                "state",
                "suspension_cause",
                "suspended_at",
                "purge_after",
            )
            .filter(plugin=plugin, org_id=org_id)
            .first()
        )
        if grant is not None:
            grant.plugin = plugin
        package = plugin.current_package
        grant_state = grant.state if grant is not None else None
        notice = revocation_notices_for([plugin])[plugin.pk]
        upgrade = _open_upgrade(plugin) if package is not None else None
        update = market_update
        status = organization_status(
            plugin_state=plugin.state if package is not None else None,
            grant_state=grant_state,
            revoked=notice is not None,
            update_pending=_update_pending(grant_state, upgrade, update),
        )

        pending_version, pending_reason = (
            _pending(plugin, grant_state, upgrade, update) if package is not None else (None, None)
        )

        actions: list[OrganizationAction] = []
        add_blocked = None
        request = None
        request_blocked = None
        if can_manage_plugins(effective):
            exceeded = (
                exceeded_resource_types(effective, package_declared_access_bits.get(package))
                if package is not None
                else ()
            )
            turns_on = self._turn_on_action(status, grant, effective.is_superadmin)
            if turns_on is not None and exceeded:
                add_blocked = AddBlocked(AddBlockedCode.ACCESS_EXCEEDS_ROLE, exceeded)
            elif turns_on is not None:
                actions.append(turns_on)
            if grant is not None and GrantAction.SUSPEND in allowed_grant_actions(grant):
                actions.append(OrganizationAction.REMOVE)
        else:
            request = self._own_request(plugin.identifier, org_id, actor)
            if status == OrganizationStatus.AVAILABLE:
                request_blocked = self._request_blocked(org_id)
                cooling_down = request is not None and request.next_request_at > self._clock()
                if request_blocked is None and not cooling_down:
                    actions.append(OrganizationAction.REQUEST)

        return OrganizationPluginState(
            plugin_identifier=plugin.identifier,
            status=status,
            actions=tuple(actions),
            add_blocked=add_blocked,
            grant=(
                GrantFacts(
                    grant.state, grant.suspension_cause, grant.suspended_at, grant.purge_after
                )
                if grant is not None
                else None
            ),
            pending_version=pending_version,
            pending_reason=pending_reason,
            revocation=RevocationFacts(notice.reason, notice.replacement_version)
            if notice is not None
            else None,
            installed_release_package=package,
            request=request,
            request_blocked=request_blocked,
        )

    def statuses_for_listings(
        self, listings: Iterable, org_id: int | None
    ) -> dict[tuple[int, str], OrganizationStatus | None]:
        """The status of each listing's plugin in organization `org_id`, by (source id, plugin
        identifier); all None without an organization.

        `listings` come from `MarketListing.objects.store_listings()`, whose `installed_*`
        facts decide a listing without a grant. One query for the organization's grants of
        the listings' plugins; when some are in use on their bound listing, a fixed number
        more for their plugins with pending packages and open upgrades, revocation notices and
        market updates.
        """
        listings = list(listings)
        if org_id is None:
            return {(listing.source_id, listing.plugin_identifier): None for listing in listings}
        grants = {
            grant.plugin.identifier: grant
            for grant in PluginGrant.objects.filter(
                org_id=org_id,
                plugin__identifier__in={listing.plugin_identifier for listing in listings},
            )
            .select_related("plugin")
            .only("id", "state", "plugin__id", "plugin__identifier", "plugin__market_source_id")
        }
        in_use = {
            grant.plugin_id
            for listing in listings
            if (grant := grants.get(listing.plugin_identifier)) is not None
            and grant.plugin.market_source_id == listing.source_id
            and grant.state in GRANT_IN_USE_STATES
        }
        plugins: dict[int, Plugin] = {}
        notices: dict = {}
        updates: dict = {}
        if in_use:
            plugins = {
                plugin.pk: plugin
                for plugin in Plugin.objects.with_upgrade_facts().filter(pk__in=in_use)
            }
            notices = revocation_notices_for(plugins.values())
            updates = market_updates_for(plugins.values())
        statuses = {}
        for listing in listings:
            key = (listing.source_id, listing.plugin_identifier)
            grant = grants.get(listing.plugin_identifier)
            if grant is None:
                bound = (
                    listing.installed_version is not None
                    and listing.installed_market_source_id == listing.source_id
                )
                statuses[key] = organization_status(
                    plugin_state=listing.installed_state if bound else None,
                    grant_state=None,
                    revoked=False,
                    update_pending=False,
                )
            elif grant.plugin.market_source_id != listing.source_id:
                statuses[key] = OrganizationStatus.UNAVAILABLE
            elif grant.plugin_id in plugins:
                plugin = plugins[grant.plugin_id]
                statuses[key] = organization_status(
                    plugin_state=plugin.state,
                    grant_state=grant.state,
                    revoked=notices.get(plugin.pk) is not None,
                    update_pending=_update_pending(
                        grant.state, _open_upgrade(plugin), updates.get(plugin.pk)
                    ),
                )
            else:
                statuses[key] = organization_status(
                    plugin_state=None, grant_state=grant.state, revoked=False, update_pending=False
                )
        return statuses

    def _turn_on_action(
        self, status: OrganizationStatus, grant: PluginGrant | None, superadmin: bool
    ) -> OrganizationAction | None:
        """Add, or resume, when the plugin's state and the suspension's cause allow it; the
        escalation ceiling is the caller's to apply."""
        if grant is None:
            return OrganizationAction.ADD if status == OrganizationStatus.AVAILABLE else None
        if GrantAction.RESUME not in allowed_grant_actions(grant):
            return None
        if superadmin or grant.suspension_cause in ORGANIZATION_RESUMABLE_CAUSES:
            return OrganizationAction.RESUME
        return None

    def _own_request(self, identifier: str, org_id: int, actor) -> RequestFacts | None:
        row = (
            PluginRequest.objects.only("requested_at", "notified_at")
            .filter(org_id=org_id, created_by=actor, plugin_identifier=identifier)
            .first()
        )
        if row is None:
            return None
        return RequestFacts(
            requested_at=row.requested_at,
            next_request_at=row.requested_at + REQUEST_COOLDOWN,
            notified=row.notified_at is not None,
        )

    def _request_blocked(self, org_id: int) -> RequestBlockedCode | None:
        if not self._notifier.is_available():
            return RequestBlockedCode.EMAIL_UNAVAILABLE
        if not request_recipients(org_id):
            return RequestBlockedCode.NO_RECIPIENT
        return None
