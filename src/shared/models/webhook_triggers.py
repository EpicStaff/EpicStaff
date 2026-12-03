"""The contract between Django and the webhook service for webhook triggers.

Django publishes the full set of live, online triggers on `TRIGGER_CONFIG_CHANNEL`; the
webhook service serves exactly that set and passes a trigger's `config_id` back with
each event it forwards, from which Django reads the organization and the path.
"""

from typing import Literal

from pydantic import BaseModel, Field, IPvAnyNetwork

TRIGGER_CONFIG_CHANNEL = "webhook_trigger_configs"
"""Redis channel Django publishes `WebhookConfigData` on."""

_CONFIG_ID_SEPARATOR = ":"


def trigger_config_id(org_id: int, path: str) -> str:
    """Return the id the webhook service serves a trigger under: `"<org_id>:<path>"`.

    The organization keeps two organizations' triggers with the same path apart.
    `parse_trigger_config_id` reads it back.
    """
    return f"{org_id}{_CONFIG_ID_SEPARATOR}{path}"


def parse_trigger_config_id(config_id: str) -> tuple[int, str] | None:
    """Read the organization id and the path from an id built by `trigger_config_id`.

    Strict, because the result scopes which organization's flows an event starts: only
    the canonical form `trigger_config_id` builds is accepted. The organization must be
    ASCII digits with no leading zero and not 0 (organization ids start at 1; no sign,
    no spaces; whitespace is refused only here). The path is any non-empty string, ":"
    included: triggers stored before path validation existed may hold one, and as the
    organization part is digits only, splitting at the first ":" returns the path exactly.
    Ids from older webhook services, such as `"direct:<org_id>:<path>"`, are refused
    rather than guessed at.

    Returns:
        `(org_id, path)`, or None when `config_id` is not in that form.
    """
    org_segment, separator, path = config_id.partition(_CONFIG_ID_SEPARATOR)
    if not separator or not path:
        return None
    is_canonical_org_id = (
        org_segment.isascii() and org_segment.isdigit() and not org_segment.startswith("0")
    )
    if not is_canonical_org_id:
        return None
    return int(org_segment), path


class WebhookTriggerAuthData(BaseModel):
    kind: Literal["webhook", "telegram"]
    header_name: str
    secret: str | None = None


class WebhookTriggerConfigData(BaseModel):
    """One webhook trigger as Django sends it to the webhook service.

    The trigger answers on /webhooks/<public_id>/<path>, and also on /webhooks/<path> while
    `legacy_path_route` is set. Django keeps at most one live trigger per path with that
    flag, so the one-segment URL never names more than one trigger.
    """

    path: str
    """The trigger's path: any non-empty string; new ones never contain "/" or ":"."""
    org_id: int
    public_id: str
    """The trigger's public id as 32 lowercase hex characters: public, fixed, unique."""
    legacy_path_route: bool = False
    source_mode: Literal["any", "list"] = "any"
    """Which senders the webhook service accepts: anyone, or only the senders inside
    `allowed_source_cidrs` as named by the trusted proxy. Checked before the secret."""
    allowed_source_cidrs: list[IPvAnyNetwork] = Field(default_factory=list)
    """The networks a `list` trigger accepts, presets already expanded; empty otherwise.
    Strict: an entry with host bits set is refused, so Django sends canonical networks."""

    auth: WebhookTriggerAuthData | None = None

    @property
    def config_id(self) -> str:
        """The id the webhook service serves this trigger under; see `trigger_config_id`."""
        return trigger_config_id(self.org_id, self.path)


class WebhookConfigData(BaseModel):
    """The full set of triggers the webhook service serves; one left out answers 404."""

    triggers: list[WebhookTriggerConfigData]
