"""Plain-text emails about the Store and its markets: how they go out, and the stale-source
alert.

Every alert renders market and user text through `plain_text` and times through `email_time`.
Sent only through a real SMTP relay: without one, Django's console backend would write every
recipient's address into the application log. No address is ever logged here.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage, get_connection
from django.db.models import F, Q
from django.template.loader import render_to_string
from django.utils import timezone
from epicstaff_plugin.contracts.market import format_timestamp
from rbac.identity.passwords.failure_description import describe_failure
from rbac.identity.passwords.smtp_config import SmtpConfigService
from utils.logger import logger

from plugins.audit import log_market_stale_alert
from plugins.models import MarketSource

STALE_SUBJECT_TEMPLATE = "plugins/market_source_stale.subject.txt"
STALE_BODY_TEMPLATE = "plugins/market_source_stale.txt"
SOURCES_PAGE_PATH = "/workspace/plugin-market/sources"
# A plugin's page on the Superadmin's plugin admin, by identifier.
PLUGIN_PAGE_PATH = "/workspace/plugins/{identifier}"
# Market text in an email is cut: the name is at most 64 characters already, the URL up to 2048.
MAX_EMAILED_URL_LENGTH = 300


@dataclass(frozen=True)
class AlertDelivery:
    """How an alert went: how many people it was for, and how many messages went out."""

    recipients: int
    delivered: int


@dataclass(frozen=True)
class EmailRecipient:
    """Who an email goes to: the user's id (what the log names) and address (never logged)."""

    user_id: int
    email: str


class MarketAlertMailer:
    """Send one plain-text email to each of a list of people.

    One message per person, so no one sees another's address. Used by the market alerts (to
    the Superadmins), by plugin requests (to an organization's admins), and later by a
    notification center.
    """

    def __init__(self, smtp_config: SmtpConfigService | None = None):
        self._smtp_config = smtp_config or SmtpConfigService()

    def is_available(self) -> bool:
        """Whether email goes through a real SMTP relay, the only way an alert is sent."""
        return self._smtp_config.is_configured()

    def send_to_superadmins(
        self, subject_template: str, body_template: str, context: dict
    ) -> AlertDelivery:
        """`send_to` every active Superadmin with an address."""
        if not self.is_available():
            return AlertDelivery(recipients=0, delivered=0)
        recipients = [
            EmailRecipient(user_id, email)
            for user_id, email in get_user_model()
            .objects.filter(is_superadmin=True, is_active=True)
            .exclude(email="")
            .order_by("pk")
            .values_list("pk", "email")
        ]
        return self.send_to(recipients, subject_template, body_template, context)

    def send_to(
        self,
        recipients: Sequence[EmailRecipient],
        subject_template: str,
        body_template: str,
        context: dict,
    ) -> AlertDelivery:
        """Render the templates with `context` and send the result to each of `recipients`.

        The subject is joined into one line. A message that fails is logged by the user's id
        and where it failed, never by address or message, and does not stop the others.
        Without an SMTP relay nothing is sent.
        """
        if not self.is_available():
            return AlertDelivery(recipients=0, delivered=0)
        subject = " ".join(render_to_string(subject_template, context).split())
        body = render_to_string(body_template, context)
        delivered = 0
        connection = get_connection(fail_silently=False)
        try:
            for recipient in recipients:
                try:
                    EmailMessage(
                        subject,
                        body,
                        settings.DEFAULT_FROM_EMAIL,
                        [recipient.email],
                        connection=connection,
                    ).send(fail_silently=False)
                except Exception as error:
                    # Not `logger.exception`: the error (a refused recipient, for one) can name
                    # the address.
                    logger.error(
                        "Market alert email to user {} failed: {}",
                        recipient.user_id,
                        describe_failure(error),
                    )
                    continue
                delivered += 1
        finally:
            connection.close()
        return AlertDelivery(recipients=len(recipients), delivered=delivered)


class MarketStaleAlert:
    """Email the Superadmins once each time a source's index expires.

    Args:
        mailer: Who gets it and how.
        clock: What "expired" is judged against.
    """

    def __init__(self, mailer: MarketAlertMailer | None = None, clock=timezone.now):
        self._mailer = mailer or MarketAlertMailer()
        self._clock = clock

    def send_if_due(self, source_id: int) -> None:
        """Send the stale-source email if the source's index has expired and no email went out
        for this expiry yet. Run after every sync attempt, good or failed.

        One claim per expiry: an update sets `stale_alert_expires_at` to the expiry only while it
        differs, and only the caller whose update changed the row sends, so concurrent syncs send
        once. A later index that expires again is a new expiry and sends again. When there were
        recipients but none of their messages could be delivered, the claim is undone so the
        next sync tries again, as it is when building or sending the email raised; with no
        recipient at all (no active Superadmin with an address) the claim stays, and the log
        line says `recipients=0`. Without an SMTP relay nothing is claimed or sent, and a warning
        (without addresses) is logged.
        """
        now = self._clock()
        source = (
            MarketSource.objects.only(
                "name",
                "base_url",
                "index_expires_at",
                "last_sync_success_at",
                "sync_error_code",
                "stale_alert_expires_at",
            )
            .filter(pk=source_id)
            .first()
        )
        if source is None or not source.index_expired(now):
            return
        if source.stale_alert_expires_at == source.index_expires_at:
            return
        if not self._mailer.is_available():
            logger.warning(
                "Market source {}: its index expired, but no stale alert was sent: email has no "
                "SMTP relay (DJANGO_EMAIL_HOST is empty)",
                source_id,
            )
            return
        claimed = (
            MarketSource.objects.filter(
                pk=source_id,
                index_expires_at=source.index_expires_at,
                index_expires_at__lte=now,
            )
            .filter(
                Q(stale_alert_expires_at__isnull=True)
                | ~Q(stale_alert_expires_at=F("index_expires_at"))
            )
            .update(stale_alert_expires_at=F("index_expires_at"))
        )
        if not claimed:
            return
        try:
            delivery = self._mailer.send_to_superadmins(
                STALE_SUBJECT_TEMPLATE, STALE_BODY_TEMPLATE, _stale_context(source)
            )
        except Exception:
            # Building or sending it failed: nothing went out.
            _undo_stale_claim(source)
            raise
        sent = delivery.delivered > 0
        if delivery.recipients and not sent:
            _undo_stale_claim(source)
        log_market_stale_alert(
            source_id=source_id,
            expires_at=format_timestamp(source.index_expires_at),
            recipients=delivery.recipients,
            sent=sent,
        )


def _undo_stale_claim(source: MarketSource) -> None:
    MarketSource.objects.filter(
        pk=source.pk, stale_alert_expires_at=source.index_expires_at
    ).update(stale_alert_expires_at=source.stale_alert_expires_at)


def _stale_context(source: MarketSource) -> dict:
    return {
        "name": plain_text(source.name),
        "url": plain_text(source.base_url)[:MAX_EMAILED_URL_LENGTH],
        "expired_at": email_time(source.index_expires_at),
        "last_success_at": email_time(source.last_sync_success_at),
        "last_error_code": source.sync_error_code or "none",
        "sources_link": frontend_link(SOURCES_PAGE_PATH),
    }


def frontend_link(path: str) -> str:
    """The address of a frontend page (`path` from the root) for an alert email."""
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}{path}"


def plugin_page_link(identifier: str) -> str:
    """The address of a plugin's page on the Superadmin's plugin admin."""
    return frontend_link(PLUGIN_PAGE_PATH.format(identifier=identifier))


def email_time(moment: datetime | None) -> str:
    """`moment` as an alert email writes it, in UTC to the minute; `never` for None."""
    if moment is None:
        return "never"
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def plain_text(text: str) -> str:
    """`text` with no control or other unprintable character, so a market's text cannot add a
    line or a header to the email."""
    return "".join(character for character in text if character.isprintable())
