"""The email to the Superadmins about new signing keys a market proposes."""

from django.db import transaction
from django.utils import timezone
from epicstaff_plugin.signing import PublicKey
from utils.logger import logger

from plugins.audit import log_market_key_proposal_alert
from plugins.market.market_alerts import (
    MAX_EMAILED_URL_LENGTH,
    SOURCES_PAGE_PATH,
    MarketAlertMailer,
    frontend_link,
    plain_text,
)
from plugins.models import MarketSource, MarketSourceKey, MarketSourceKeyStatus

SUBJECT_TEMPLATE = "plugins/market_key_proposed.subject.txt"
BODY_TEMPLATE = "plugins/market_key_proposed.txt"


class MarketKeyProposalAlert:
    """Email the Superadmins once about each key a source's market proposes.

    Args:
        mailer: Who gets it and how.
        clock: When a proposal is claimed.
    """

    def __init__(self, mailer: MarketAlertMailer | None = None, clock=timezone.now):
        self._mailer = mailer or MarketAlertMailer()
        self._clock = clock

    def send(self, source_id: int) -> None:
        """Send one email about every proposed key of the source nobody was emailed about yet.

        Run after every sync attempt, accepted or not: a market's proposal can arrive with a
        sync that fails. All the keys one run finds go out in one email per Superadmin. Each
        proposal is claimed first (`notified_at` set, under a row lock that skips a row another
        worker holds), so concurrent workers never email about the same key twice. When
        building or sending the email raised, or there were recipients but none of their
        messages could be delivered, the claim is undone so the next sync tries again; with no
        recipient at all the claim stays, and the log line says `recipients=0`. Without an
        SMTP relay nothing is claimed or sent, and a warning (without addresses) is logged.
        """
        waiting = MarketSourceKey.objects.filter(
            source_id=source_id, status=MarketSourceKeyStatus.PROPOSED, notified_at__isnull=True
        )
        if not waiting.exists():
            return
        if not self._mailer.is_available():
            logger.warning(
                "Market source {}: its market proposes a new signing key, but no email was sent: "
                "email has no SMTP relay (DJANGO_EMAIL_HOST is empty)",
                source_id,
            )
            return
        source = MarketSource.objects.only("name", "base_url").filter(pk=source_id).first()
        if source is None:
            return
        claimed_at = self._clock()
        with transaction.atomic():
            claimed = list(
                waiting.select_for_update(skip_locked=True)
                .order_by("proposed_at", "id")
                .only("id", "key_id", "public_key", "endorsed_by_key_id")
            )
            MarketSourceKey.objects.filter(pk__in=[key.pk for key in claimed]).update(
                notified_at=claimed_at
            )
        if not claimed:
            return
        try:
            delivery = self._mailer.send_to_superadmins(
                SUBJECT_TEMPLATE, BODY_TEMPLATE, _context(source, claimed)
            )
        except Exception:
            # Building or sending it failed: nothing went out.
            _undo_claim(claimed, claimed_at)
            raise
        sent = delivery.delivered > 0
        if delivery.recipients and not sent:
            _undo_claim(claimed, claimed_at)
        log_market_key_proposal_alert(
            source_id=source_id, keys=len(claimed), recipients=delivery.recipients, sent=sent
        )


def _undo_claim(keys: list[MarketSourceKey], claimed_at) -> None:
    MarketSourceKey.objects.filter(pk__in=[key.pk for key in keys], notified_at=claimed_at).update(
        notified_at=None
    )


def _context(source: MarketSource, keys: list[MarketSourceKey]) -> dict:
    return {
        "name": plain_text(source.name),
        "url": plain_text(source.base_url)[:MAX_EMAILED_URL_LENGTH],
        "keys": [
            {
                "key_id": key.key_id,
                "fingerprint": PublicKey.from_text(key.public_key).fingerprint,
                "endorsed_by_key_id": key.endorsed_by_key_id,
            }
            for key in keys
        ],
        "sources_link": frontend_link(SOURCES_PAGE_PATH),
    }
