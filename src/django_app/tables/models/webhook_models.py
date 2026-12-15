import uuid
from typing import ClassVar

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel

from tables.models.base_models import (
    ActiveManager,
    DeletedManager,
    EnabledToggleFields,
    EnabledToggleManager,
    SoftDeleteFields,
    SoftDeleteMixin,
    soft_delete_consistency_constraint,
)


class WebhookTriggerAuthKind(models.TextChoices):
    WEBHOOK = "webhook"  # EPICSTAFF_API_KEY header, user-settable secret
    TELEGRAM = "telegram"  # X-Telegram-Bot-Api-Secret-Token, user-settable secret


class WebhookTriggerAuth(SoftDeleteFields):
    HEADER_NAMES = {
        WebhookTriggerAuthKind.WEBHOOK: "EPICSTAFF_API_KEY",
        WebhookTriggerAuthKind.TELEGRAM: "X-Telegram-Bot-Api-Secret-Token",
    }

    trigger = models.OneToOneField(
        "WebhookTrigger",
        on_delete=models.CASCADE,
        related_name="auth",
    )
    kind = models.CharField(max_length=16, choices=WebhookTriggerAuthKind.choices)
    secret = models.ForeignKey(
        "Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="webhook_trigger_auths",
    )
    registered_webhook_url = models.CharField(max_length=500, null=True, blank=True)
    registered_bot_api_key_secret_id = models.PositiveBigIntegerField(null=True, blank=True)
    registered_secret_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        help_text=(
            "The `secret_id` this credential's outbound setWebhook call "
            "(Telegram only) last targeted. The user can change `secret` at "
            "any time via the trigger API -- comparing against this lets a "
            "resync detect that change and re-push to Telegram, even when "
            "the URL and bot key are both unchanged."
        ),
    )

    @property
    def header_name(self) -> str | None:
        """The request header carrying this trigger's secret; None for a kind with no
        header in HEADER_NAMES."""
        return self.HEADER_NAMES.get(self.kind)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]

    def __str__(self):
        return f"WebhookTriggerAuth({self.kind}) for trigger {self.trigger_id}"


# Every writer of `WebhookTrigger.path` must apply this, including serializers that
# replace the generated field validators: the webhook service reads one URL segment as
# a legacy path and two as <trigger public id>/<path>, so a path with "/" would be
# routed as another trigger's id or as an old URL.
webhook_path_validator = RegexValidator(
    regex=r"^[a-zA-Z0-9]{1}[a-zA-Z0-9-_]*$",
    message="Path may only contain letters, numbers, hyphens, and underscores, and must start with a letter or number.",
)


class WebhookSourceMode(models.TextChoices):
    """Which senders a webhook trigger accepts requests from."""

    ANY = "any"
    LIST = "list"


class WebhookTrigger(OrgScopedModel, LastEditTrackedModel, EnabledToggleFields, SoftDeleteMixin):
    """A public webhook endpoint, reached at /webhooks/<public_id hex>/<path> on this
    server's public address (`WEBHOOK_PUBLIC_BASE_URL`).

    `path` is unique among the live triggers of its organization; two organizations
    may use the same path, and `public_id` tells their URLs apart. In the recycle bin
    its auth is binned with it, and flow nodes keep their link to it
    (soft_delete_keeps_references) so a restore reconnects them.

    `source_mode` and `allowed_source_cidrs` limit who may send to it; the webhook
    service refuses any other sender before it checks the secret.

    `is_enabled` (from EnabledToggleFields) is the Online / Offline switch. An offline
    trigger is left out of the config set sent to the webhook service, so its URLs
    answer 404; unlike the recycle bin it keeps its path and its auth, so switching it
    back on serves the same URL again. `objects` keeps offline triggers (an operator
    must find them to switch them back on); `enabled_objects` leaves out both offline
    and binned ones.
    """

    soft_delete_keeps_references: ClassVar[bool] = True

    objects = ActiveManager()
    deleted_objects = DeletedManager()
    all_objects = models.Manager()
    enabled_objects = EnabledToggleManager()

    path = models.CharField(max_length=255, validators=[webhook_path_validator])
    # Nullable because triggers created before this column existed have no known
    # creation time; they stay NULL rather than getting a guessed one.
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    # The first segment of the trigger's URL. Public: it names the trigger, the trigger's
    # auth secret authenticates the sender. Fixed for the trigger's life, since every URL
    # handed to a sender holds it; an imported trigger is a new trigger with a new id.
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    # The trigger also answers on the old one-segment URL /webhooks/<path>, which
    # senders configured before URLs carried the trigger's id still call. Only triggers
    # that existed at that upgrade have it; once cleared it is never set again.
    legacy_path_route = models.BooleanField(default=False, editable=False)
    source_mode = models.CharField(
        max_length=8, choices=WebhookSourceMode.choices, default=WebhookSourceMode.ANY
    )
    # Used only in `list` mode, empty otherwise. Each entry is a normalised IP network
    # ("10.0.0.0/8", "203.0.113.7/32") or a preset name ("preset:telegram"); presets are
    # expanded only when the config is sent to the webhook service, so a release that
    # updates a preset's ranges updates every trigger that uses it.
    allowed_source_cidrs = models.JSONField(default=list, blank=True)

    class Meta(OrgScopedModel.Meta):
        abstract = False
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["org", "path"],
                condition=models.Q(active=True),
                name="unique_live_webhook_path_per_org",
            ),
            # The old URL names no trigger id, so one live trigger at most may answer it.
            models.UniqueConstraint(
                fields=["path"],
                condition=models.Q(active=True, legacy_path_route=True),
                name="unique_live_legacy_webhook_path",
            ),
        ]

    def get_webhook_url(self) -> str:
        """Return this server's public address, which every trigger is reached on.

        It does not depend on the trigger's state: whether a binned or offline trigger
        has an address to show is the caller's decision. The caller appends the route
        (/webhooks/..., /voice/...).
        """
        return settings.WEBHOOK_PUBLIC_BASE_URL

    def __str__(self):
        return self.path
