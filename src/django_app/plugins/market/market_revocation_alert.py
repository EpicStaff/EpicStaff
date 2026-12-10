"""The email to the Superadmins about installed plugins their market revoked."""

from django.db import transaction
from django.utils import timezone
from epicstaff_plugin.contracts.versions import is_newer
from utils.logger import logger

from plugins.audit import log_market_revocation_alert
from plugins.market.market_alerts import (
    MarketAlertMailer,
    email_time,
    plain_text,
    plugin_page_link,
)
from plugins.market.market_updates import MarketUpdate, market_updates_for
from plugins.models import Plugin, PluginRevocationNotice

SUBJECT_TEMPLATE = "plugins/market_plugin_revoked.subject.txt"
BODY_TEMPLATE = "plugins/market_plugin_revoked.txt"


class MarketRevocationAlert:
    """Email the Superadmins once about each revocation of a version a plugin runs.

    Args:
        mailer: Who gets it and how.
        clock: When a notice is claimed.
    """

    def __init__(self, mailer: MarketAlertMailer | None = None, clock=timezone.now):
        self._mailer = mailer or MarketAlertMailer()
        self._clock = clock

    def send(self, source_id: int, notice_ids: list[int]) -> None:
        """Send one email about every notice of `notice_ids` nobody was emailed about yet.

        All the notices one sync of a source found go out in one email per Superadmin, naming
        each plugin. Each notice is claimed first (`notified_at` set, under a row lock that
        skips a notice another worker holds), so concurrent workers never email about the same
        notice twice. When building or sending the email raised, or there were recipients but
        none of their messages could be delivered, the claim is undone so the next sync the
        source accepts tries again; with no recipient at all the claim stays, and the log line
        says `recipients=0`. Without an SMTP relay nothing is claimed or sent, and a warning
        (without addresses) is logged.
        """
        if not notice_ids:
            return
        if not self._mailer.is_available():
            logger.warning(
                "Market source {}: {} installed plugin versions are revoked, but no email was "
                "sent: email has no SMTP relay (DJANGO_EMAIL_HOST is empty)",
                source_id,
                len(notice_ids),
            )
            return
        claimed_at = self._clock()
        with transaction.atomic():
            claimed = list(
                PluginRevocationNotice.objects.select_for_update(of=("self",), skip_locked=True)
                .filter(pk__in=notice_ids, notified_at__isnull=True, withdrawn_at__isnull=True)
                .order_by("pk")
            )
            PluginRevocationNotice.objects.filter(pk__in=[notice.pk for notice in claimed]).update(
                notified_at=claimed_at
            )
        if not claimed:
            return
        try:
            delivery = self._mailer.send_to_superadmins(
                SUBJECT_TEMPLATE, BODY_TEMPLATE, _context(claimed)
            )
        except Exception:
            # Building it failed (a plugin deleted since the claim, say): nothing went out.
            _undo_claim(claimed, claimed_at)
            raise
        sent = delivery.delivered > 0
        if delivery.recipients and not sent:
            _undo_claim(claimed, claimed_at)
        log_market_revocation_alert(
            source_id=source_id,
            notices=len(claimed),
            recipients=delivery.recipients,
            sent=sent,
        )


def _undo_claim(notices: list[PluginRevocationNotice], claimed_at) -> None:
    PluginRevocationNotice.objects.filter(
        pk__in=[notice.pk for notice in notices], notified_at=claimed_at
    ).update(notified_at=None)


def _context(notices: list[PluginRevocationNotice]) -> dict:
    plugins = (
        Plugin.objects.select_related("current_package")
        .defer("current_package__icon_bytes", "current_package__manifest")
        .in_bulk({notice.plugin_id for notice in notices})
    )
    updates = market_updates_for(plugins.values())
    return {
        "market": plain_text(notices[0].source_name),
        "notices": [
            {
                "name": plain_text(plugins[notice.plugin_id].name),
                "identifier": plugins[notice.plugin_id].identifier,
                "version": notice.version,
                "reason": plain_text(notice.reason),
                "revoked_at": email_time(notice.revoked_at),
                "replacement": _replacement(notice, updates[notice.plugin_id]),
                "link": plugin_page_link(plugins[notice.plugin_id].identifier),
            }
            for notice in notices
        ],
    }


def _replacement(notice: PluginRevocationNotice, update: MarketUpdate | None) -> str:
    """What the email says about moving off the revoked version."""
    offered = f"; the market offers an update to {update.version}" if update else ""
    replacement = notice.replacement_version
    if replacement is None:
        return f"none named{offered}"
    if not is_newer(replacement, notice.version):
        return (
            f"{replacement}, which is older than the installed version; EpicStaff does not "
            f"downgrade{offered}"
        )
    return f"{replacement}{offered or '; no update is offered yet'}"
