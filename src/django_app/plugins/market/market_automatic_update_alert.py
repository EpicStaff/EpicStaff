"""The email to the Superadmins about automatic plugin updates that failed."""

from django.db import transaction
from django.utils import timezone
from utils.logger import logger

from plugins.audit import log_market_automatic_update_alert
from plugins.market.market_alerts import (
    MAX_EMAILED_URL_LENGTH,
    MarketAlertMailer,
    plain_text,
    plugin_page_link,
)
from plugins.models import AutomaticUpdateOutcome, PluginAutomaticUpdateAttempt
from plugins.models.plugin import MARKET_SOURCE_DETAIL_FIELDS

SUBJECT_TEMPLATE = "plugins/market_automatic_update_failed.subject.txt"
BODY_TEMPLATE = "plugins/market_automatic_update_failed.txt"


class MarketAutomaticUpdateAlert:
    """Email the Superadmins once about each failed version of an automatic update.

    Args:
        mailer: Who gets it and how.
        clock: When an attempt is claimed.
    """

    def __init__(self, mailer: MarketAlertMailer | None = None, clock=timezone.now):
        self._mailer = mailer or MarketAlertMailer()
        self._clock = clock

    def send(self, attempt_ids: list[int]) -> None:
        """Send one email about every failed attempt of `attempt_ids` nobody was emailed about.

        One email per Superadmin for all of them. Each attempt is claimed first (`alerted_at`
        set, under a row lock that skips an attempt another worker holds), so no attempt is
        emailed twice. When building or sending the email raised, or there were recipients but
        none of their messages could be delivered, the claim is undone; the attempt is then
        emailed with the next failure the same caller reports, or never, as the failed version
        is not tried again. With no recipient at all the claim stays. Without an SMTP relay
        nothing is claimed or sent, and a warning (without addresses) is logged.
        """
        if not attempt_ids:
            return
        if not self._mailer.is_available():
            logger.warning(
                "{} automatic plugin updates failed, but no email was sent: email has no SMTP "
                "relay (DJANGO_EMAIL_HOST is empty)",
                len(attempt_ids),
            )
            return
        claimed_at = self._clock()
        with transaction.atomic():
            claimed = list(
                PluginAutomaticUpdateAttempt.objects.select_for_update(
                    of=("self",), skip_locked=True
                )
                .filter(
                    pk__in=attempt_ids,
                    outcome=AutomaticUpdateOutcome.FAILED,
                    alerted_at__isnull=True,
                )
                .select_related("plugin", "plugin__market_source")
                .defer(
                    *(f"plugin__market_source__{field}" for field in MARKET_SOURCE_DETAIL_FIELDS)
                )
                .order_by("pk")
            )
            PluginAutomaticUpdateAttempt.objects.filter(
                pk__in=[attempt.pk for attempt in claimed]
            ).update(alerted_at=claimed_at)
        if not claimed:
            return
        try:
            delivery = self._mailer.send_to_superadmins(
                SUBJECT_TEMPLATE,
                BODY_TEMPLATE,
                {"attempts": [_row(attempt) for attempt in claimed]},
            )
        except Exception:
            # Building or sending it failed: nothing went out.
            _undo_claim(claimed, claimed_at)
            raise
        sent = delivery.delivered > 0
        if delivery.recipients and not sent:
            _undo_claim(claimed, claimed_at)
        log_market_automatic_update_alert(
            attempts=len(claimed), recipients=delivery.recipients, sent=sent
        )


def _undo_claim(attempts: list[PluginAutomaticUpdateAttempt], claimed_at) -> None:
    PluginAutomaticUpdateAttempt.objects.filter(
        pk__in=[attempt.pk for attempt in attempts], alerted_at=claimed_at
    ).update(alerted_at=None)


def _row(attempt: PluginAutomaticUpdateAttempt) -> dict:
    plugin = attempt.plugin
    source = plugin.market_source
    return {
        "name": plain_text(plugin.name),
        "identifier": plugin.identifier,
        "version": attempt.version,
        "market": (
            plain_text(source.name)
            if source is not None
            else plain_text(plugin.market_source_url or "")[:MAX_EMAILED_URL_LENGTH]
        ),
        "message": plain_text(attempt.message or ""),
        "link": plugin_page_link(plugin.identifier),
    }
