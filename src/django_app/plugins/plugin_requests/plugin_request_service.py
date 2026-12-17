"""A member asks their organization's admins to add a plugin.

The request is recorded (`PluginRequest`), rate-limited (`request_rules`), and its admins are
told through a `PluginRequestNotifier`, at most once per organization and plugin per email
window. Order of work: the eligibility checks; the notifier can reach someone; there is someone
to reach; then, in one transaction holding the requester's membership row, the limits and the
row, which claims the email window (`notified_at`) when the admins are to be told, so a second
member asking while the mail goes out sees the window taken; then the notification, outside the
transaction, so a slow mail server holds no lock. When nothing could be delivered the row is put
back as it was, the claim with it, so a failed send neither counts against the member's limits
nor leaves a request nobody heard of.
"""

from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from rbac.access.effective import EffectivePermissions
from rbac.access.org_context import OrgContextService
from rbac.identity.passwords.failure_description import describe_failure
from rest_framework import serializers
from utils.exceptions import CustomAPIExeption
from utils.logger import logger

from plugins.access.plugin_management import can_manage_plugins
from plugins.audit import log_plugin_request_refused, log_plugin_requested
from plugins.exceptions import (
    PluginAlreadyGrantedError,
    PluginNotFoundError,
    PluginNotRunningError,
    PluginRequestEmailUnavailableError,
    PluginRequestNoRecipientError,
    PluginRequestNotDeliveredError,
    PluginRequestNotNeededError,
    PluginRequestTooSoonError,
)
from plugins.market.market_alerts import email_time
from plugins.models import Plugin, PluginGrant, PluginRequest, PluginState
from plugins.plugin_requests.plugin_request_notifier import PluginRequestNotifier
from plugins.plugin_requests.request_rules import (
    ADMIN_EMAIL_WINDOW,
    MAX_REQUESTS_PER_DAY,
    REQUEST_COOLDOWN,
    REQUESTS_PER_DAY_WINDOW,
    request_recipients,
)


class PluginRequestService:
    """Record a member's request for a plugin and tell the organization's admins.

    Args:
        notifier: How the admins are told; the only part that knows about email.
        clock: What the limits and windows are judged against.
    """

    def __init__(self, notifier: PluginRequestNotifier, clock=timezone.now):
        self._notifier = notifier
        self._clock = clock

    def request(
        self, identifier: str, org_id: int, actor, effective: EffectivePermissions
    ) -> PluginRequest:
        """Record `actor`'s request that organization `org_id` add the plugin, and tell its
        admins unless they were told about it within the email window.

        `org_id` is the active organization, already resolved for `actor`, whose permissions
        there are `effective`. Returns the row, with `notified_at` set when the admins were
        told this time.

        Raises:
            PluginRequestNotNeededError: The caller can add plugins to the organization.
            PluginNotFoundError: No plugin with this identifier has an approved version.
            PluginNotRunningError: The plugin is not running.
            PluginAlreadyGrantedError: The organization has a grant of it, in any state.
            PluginRequestEmailUnavailableError: The notifier can reach nobody now.
            PluginRequestNoRecipientError: Nobody in the organization who can add plugins has an
                address.
            PluginRequestTooSoonError: Within the cooldown for this plugin, or over the daily
                limit.
            PluginRequestNotDeliveredError: No admin could be told; nothing stays recorded.
        """
        try:
            return self._request(identifier, org_id, actor, effective)
        except CustomAPIExeption as error:
            log_plugin_request_refused(
                requester_id=actor.pk, org_id=org_id, identifier=identifier, code=error.default_code
            )
            raise

    def _request(
        self, identifier: str, org_id: int, actor, effective: EffectivePermissions
    ) -> PluginRequest:
        if can_manage_plugins(effective):
            raise PluginRequestNotNeededError()
        plugin = (
            Plugin.objects.only("id", "identifier", "state", "market_source_id")
            .filter(identifier=identifier, current_package__isnull=False)
            .first()
        )
        if plugin is None:
            raise PluginNotFoundError()
        if plugin.state != PluginState.RUNNING:
            raise PluginNotRunningError()
        if PluginGrant.objects.filter(plugin=plugin, org_id=org_id).exists():
            raise PluginAlreadyGrantedError()
        if not self._notifier.is_available():
            raise PluginRequestEmailUnavailableError()
        recipients = request_recipients(org_id)
        if not recipients:
            raise PluginRequestNoRecipientError()

        now = self._clock()
        with transaction.atomic():
            row, previous, notify = self._record(plugin, org_id, actor, now)
        delivered = self._notify(row, recipients, previous) if notify else 0
        log_plugin_requested(
            requester_id=actor.pk,
            org_id=org_id,
            identifier=identifier,
            source_id=row.source_id,
            recipients=len(recipients) if notify else 0,
            delivered=delivered,
            notified=notify,
        )
        return row

    def _record(
        self, plugin: Plugin, org_id: int, actor, now: datetime
    ) -> tuple[PluginRequest, "_PreviousRequest | None", bool]:
        """Check the limits and write the row, holding the requester's membership row so two
        requests of one person cannot both pass. Returns the row, what it held before (None
        for a new one), and whether the admins are to be told; when they are, the row's
        `notified_at` already claims the email window.

        Raises:
            OrgMembershipRequiredError: The requester left the organization meanwhile.
        """
        OrgContextService().assert_membership(actor, org_id, lock=True)
        requester_rows = PluginRequest.objects.filter(org_id=org_id, created_by=actor)
        row = requester_rows.filter(plugin_identifier=plugin.identifier).first()
        if row is not None and row.requested_at > now - REQUEST_COOLDOWN:
            next_request_at = row.requested_at + REQUEST_COOLDOWN
            raise _too_soon(
                f"You asked for this plugin on {email_time(row.requested_at)}. You can ask "
                f"again from {email_time(next_request_at)}.",
                next_request_at,
                now,
            )
        recent = list(
            requester_rows.filter(requested_at__gt=now - REQUESTS_PER_DAY_WINDOW)
            .order_by("requested_at")
            .values_list("requested_at", flat=True)
        )
        if len(recent) >= MAX_REQUESTS_PER_DAY:
            next_request_at = recent[len(recent) - MAX_REQUESTS_PER_DAY] + REQUESTS_PER_DAY_WINDOW
            raise _too_soon(
                f"You can send at most {MAX_REQUESTS_PER_DAY} plugin requests a day. You can "
                f"send the next one from {email_time(next_request_at)}.",
                next_request_at,
                now,
            )
        notify = not PluginRequest.objects.filter(
            org_id=org_id,
            plugin_identifier=plugin.identifier,
            notified_at__gt=now - ADMIN_EMAIL_WINDOW,
        ).exists()
        notified_at = now if notify else None
        if row is None:
            row = PluginRequest.objects.create(
                org_id=org_id,
                created_by=actor,
                plugin_identifier=plugin.identifier,
                source_id=plugin.market_source_id,
                requested_at=now,
                notified_at=notified_at,
            )
            return row, None, notify
        previous = _PreviousRequest(row.requested_at, row.notified_at, row.source_id)
        row.requested_at = now
        row.notified_at = notified_at
        row.source_id = plugin.market_source_id
        row.save(update_fields=["requested_at", "notified_at", "source"])
        return row, previous, notify

    def _notify(self, row: PluginRequest, recipients, previous: "_PreviousRequest | None") -> int:
        """Tell the admins and return how many were told; when nobody could be, put the row
        back, its claim on the email window with it, and refuse."""
        loaded = PluginRequest.objects.select_related("org", "created_by", "source").get(pk=row.pk)
        try:
            delivery = self._notifier.notify(loaded, recipients)
        except Exception as error:
            # Building or sending it failed before anyone was told: undo, so the member can
            # try again at once. Not `logger.exception`: the error can name an address.
            logger.error("Plugin request {} could not be sent: {}", row.pk, describe_failure(error))
            _undo(row, previous)
            raise PluginRequestNotDeliveredError() from None
        if delivery.delivered == 0:
            _undo(row, previous)
            raise PluginRequestNotDeliveredError()
        return delivery.delivered


@dataclass(frozen=True)
class _PreviousRequest:
    """What a requester's row held before this request, to put back when nothing was sent."""

    requested_at: datetime
    notified_at: datetime | None
    source_id: int | None


def _undo(row: PluginRequest, previous: _PreviousRequest | None) -> None:
    if previous is None:
        PluginRequest.objects.filter(pk=row.pk).delete()
        return
    PluginRequest.objects.filter(pk=row.pk).update(
        requested_at=previous.requested_at,
        notified_at=previous.notified_at,
        source_id=previous.source_id,
    )


def _too_soon(detail: str, next_request_at: datetime, now: datetime) -> PluginRequestTooSoonError:
    return PluginRequestTooSoonError(
        detail,
        next_request_at=serializers.DateTimeField().to_representation(next_request_at),
        retry_after_seconds=int((next_request_at - now).total_seconds() + 0.999),
    )
