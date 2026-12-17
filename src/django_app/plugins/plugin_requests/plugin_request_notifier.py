"""How an organization's admins learn that a member asked for a plugin: by email today.

`PluginRequestService` owns the request rules and rows and is handed a notifier, so a
notification center can later supply its own and read the same rows, with neither the service
nor its endpoint changing. `default_request_notifier` is the one place the notifier is chosen:
the request endpoint hands the same instance to `PluginRequestService` and to the state reader
(`OrganizationPluginStateReader`, whose `request_blocked` asks it), so the page and the
endpoint never disagree about whether a request can be sent. To add a notifier: implement
`PluginRequestNotifier`, then return it from `default_request_notifier`.

The email names the requester by their address, the identity EpicStaff verified. Their display
name is free text they chose, so it never reaches the subject, and the body shows it cut short
and labelled as theirs.
"""

from collections.abc import Sequence
from typing import Protocol

from plugins.market.market_alerts import (
    MAX_EMAILED_URL_LENGTH,
    AlertDelivery,
    EmailRecipient,
    MarketAlertMailer,
    email_time,
    frontend_link,
    plain_text,
)
from plugins.models import Plugin, PluginRequest

SUBJECT_TEMPLATE = "plugins/plugin_requested.subject.txt"
BODY_TEMPLATE = "plugins/plugin_requested.txt"
STORE_PATH = "/plugin-store"
# The requester's display name is free text: shown cut to this, and only in the body.
MAX_EMAILED_DISPLAY_NAME_LENGTH = 64


class PluginRequestNotifier(Protocol):
    def is_available(self) -> bool:
        """Whether a request can reach anyone now; a request is refused when it cannot."""
        ...

    def notify(self, request: PluginRequest, recipients: Sequence[EmailRecipient]) -> AlertDelivery:
        """Tell each of `recipients` about `request`, which comes with its organization,
        requester and source. Returns how many were told."""
        ...


class EmailPluginRequestNotifier:
    """One plain-text email per admin, built only from what EpicStaff holds: no text of the
    requester's own reaches it."""

    def __init__(self, mailer: MarketAlertMailer | None = None):
        self._mailer = mailer or MarketAlertMailer()

    def is_available(self) -> bool:
        return self._mailer.is_available()

    def notify(self, request: PluginRequest, recipients: Sequence[EmailRecipient]) -> AlertDelivery:
        return self._mailer.send_to(
            recipients, SUBJECT_TEMPLATE, BODY_TEMPLATE, request_email_context(request)
        )


def default_request_notifier() -> PluginRequestNotifier:
    """The notifier requests go through on this EpicStaff: email today."""
    return EmailPluginRequestNotifier()


def request_email_context(request: PluginRequest) -> dict:
    """What the request email shows: every value as plain text, so none can add a line or a
    header. The link opens the plugin's page in the Store when the request names its source."""
    plugin = (
        Plugin.objects.filter(identifier=request.plugin_identifier)
        .values("name", "market_source_url")
        .first()
    ) or {"name": request.plugin_identifier, "market_source_url": None}
    requester = request.created_by
    source = request.source
    path = (
        f"{STORE_PATH}/{source.pk}/{request.plugin_identifier}"
        if source is not None
        else STORE_PATH
    )
    return {
        "plugin": plain_text(plugin["name"]),
        "identifier": plain_text(request.plugin_identifier),
        "source": _source_words(source, plugin["market_source_url"]),
        "requester_email": plain_text(requester.email),
        "requester_name": _cut(plain_text(requester.effective_display_name)),
        "organization": plain_text(request.org.name),
        "requested_at": email_time(request.requested_at),
        "link": frontend_link(path),
    }


def _source_words(source, market_source_url: str | None) -> str:
    if source is not None:
        return plain_text(source.name)
    if market_source_url is not None:
        url = plain_text(market_source_url)[:MAX_EMAILED_URL_LENGTH]
        return f"a market source that has since been removed ({url})"
    return "none (installed from an uploaded package)"


def _cut(text: str) -> str:
    if len(text) <= MAX_EMAILED_DISPLAY_NAME_LENGTH:
        return text
    return text[: MAX_EMAILED_DISPLAY_NAME_LENGTH - 1] + "…"
