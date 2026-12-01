import uuid
from typing import ClassVar, Protocol

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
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


class ProviderType(models.TextChoices):
    NGROK = "ngrok"
    DIRECT = "direct"


class TunnelConfig(Protocol):
    def get_webhook_url(self) -> str | None: ...
    def get_redis_key(self) -> str: ...


class NgrokWebhookConfig(SoftDeleteFields):
    """A trigger's ngrok tunnel. Binned with its trigger: register_webhooks() reads
    `objects` of online triggers only, so the tunnel closes while the trigger is in
    the recycle bin or offline."""

    class Region(models.TextChoices):
        US = ("us",)
        EU = ("eu",)
        AP = ("ap",)

    name = models.CharField(
        max_length=50,
    )

    auth_token_secret = models.ForeignKey(
        "Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="ngrok_webhook_configs",
    )

    domain = models.CharField(max_length=255, blank=True, null=True, help_text="Your domain")

    region = models.CharField(max_length=2, choices=Region.choices, default=Region.EU)

    trigger = models.OneToOneField(
        "WebhookTrigger",
        related_name="ngrok",
        on_delete=models.CASCADE,
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]

    def get_webhook_url(self):
        if self.domain:
            return f"https://{self.domain}"
        return None

    def get_redis_key(self) -> str:
        return f"ngrok:{self.trigger.org_id}:{self.trigger.path}"


class DirectWebhookConfig(SoftDeleteFields):
    """Marks a trigger as reached on this server's own public address, with no tunnel;
    binned with its trigger, like NgrokWebhookConfig."""

    trigger = models.OneToOneField(
        "WebhookTrigger",
        related_name="direct",
        on_delete=models.CASCADE,
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]

    def get_webhook_url(self) -> str | None:
        """Return this server's public address, or None when it is not set.

        The caller appends the route (/webhooks/..., /voice/...).
        """
        return settings.WEBHOOK_PUBLIC_BASE_URL

    def get_redis_key(self) -> str:
        """Must stay byte-for-byte in sync with `BaseTunnelConfigData.unique_id`
        -- see `NgrokWebhookConfig.get_redis_key` docstring."""
        return f"direct:{self.trigger.org_id}:{self.trigger.path}"

    def __str__(self):
        return f"direct:{self.trigger.path}"


class WebhookTriggerAuthKind(models.TextChoices):
    WEBHOOK = "webhook"  # EPICSTAFF_API_KEY header, user-settable secret
    TELEGRAM = "telegram"  # X-Telegram-Bot-Api-Secret-Token, user-settable secret
    TWILIO = "twilio"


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
        """`None` for `kind=twilio` -- that strategy has no `src/webhook`
        header check (see `WebhookTriggerAuthKind.TWILIO`)."""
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
    """A public webhook endpoint, reached at /webhooks/<public_id hex>/<path>.

    `path` is unique among the live triggers of its organization; two organizations
    may use the same path, and `public_id` tells their URLs apart. In the recycle bin
    its tunnel and auth are binned with it, and flow nodes and Twilio channels keep
    their link to it (soft_delete_keeps_references) so a restore reconnects them.

    `source_mode` and `allowed_source_cidrs` limit who may send to it; the webhook
    service refuses any other sender before it checks the secret.

    `is_enabled` (from EnabledToggleFields) is the Online / Offline switch. An offline
    trigger is left out of the config set sent to the webhook service, so its URLs
    answer 404 and its ngrok tunnel closes, and the realtime service refuses calls to a
    Twilio channel that uses it (any provider); unlike the recycle bin it keeps its path,
    its configs and its auth, so switching it back on serves the same URL again.
    `objects` keeps offline triggers (an operator must find them to switch them back
    on); `enabled_objects` leaves out both offline and binned ones.
    """

    soft_delete_keeps_references: ClassVar[bool] = True

    objects = ActiveManager()
    deleted_objects = DeletedManager()
    all_objects = models.Manager()
    enabled_objects = EnabledToggleManager()

    path = models.CharField(max_length=255, validators=[webhook_path_validator])
    provider_type = models.CharField(
        max_length=20,
        choices=ProviderType.choices,
        null=True,
        blank=True,
    )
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

    def get_active_config(self) -> "TunnelConfig | None":
        # The reverse one-to-one accessors read binned configs too.
        if not self.active:
            return None
        if self.provider_type == ProviderType.NGROK:
            try:
                return self.ngrok
            except ObjectDoesNotExist:
                return None
        if self.provider_type == ProviderType.DIRECT:
            try:
                return self.direct
            except ObjectDoesNotExist:
                return None
        return None

    def __str__(self):
        return self.path


# ---------------------------------------------------------------------------
# Generic communication channel models
# ---------------------------------------------------------------------------


class RealtimeChannel(OrgScopedModel, LastEditTrackedModel, EnabledToggleFields, SoftDeleteMixin):
    """
    A named, typed communication channel linked to a RealtimeAgent.

    The `token` (UUID) uniquely identifies this channel and is used in
    webhook URLs (e.g. /voice/{token}/) so that incoming calls can be
    routed to the correct agent without enumeration risk.

    Designed to be extensible: add a new ChannelType and a corresponding
    detail model (e.g. WhatsAppChannel, TelegramChannel) following the
    same OneToOneField pattern as TwilioChannel.

    `is_enabled` (and the `objects`/`enabled_objects` manager split) comes
    from EnabledToggleFields -- see its docstring for why this is not
    SoftDeleteFields.

    It's also a recycle-bin root, with its Twilio settings binned alongside.
    `objects` hides channels in the bin but keeps disabled ones, so an
    operator still sees and re-enables them; `enabled_objects` hides both.
    Rows that use the channel keep their link while it's binned
    (soft_delete_keeps_references).
    """

    soft_delete_keeps_references: ClassVar[bool] = True

    objects = ActiveManager()
    deleted_objects = DeletedManager()
    all_objects = models.Manager()
    enabled_objects = EnabledToggleManager()

    class ChannelType(models.TextChoices):
        TWILIO = "twilio", "Twilio"
        # future: WHATSAPP = "whatsapp", "WhatsApp"
        # future: TELEGRAM = "telegram", "Telegram"

    class Meta(OrgScopedModel.Meta):
        abstract = False
        db_table = "realtime_channel"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]

    name = models.CharField(max_length=250)
    channel_type = models.CharField(
        max_length=50, choices=ChannelType.choices, default=ChannelType.TWILIO
    )
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    realtime_agent = models.ForeignKey(
        "RealtimeAgent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="channels",
    )
    realtime_agent_definition = models.ForeignKey(
        "RealtimeAgentDefinition",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="channels",
    )
    # Nullable because channels created before this column existed have no known
    # creation time; they stay NULL rather than getting a guessed one.
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def clean(self):
        # A channel answers to exactly one destination — either a staff
        # RealtimeAgent or a RealtimeAgentDefinition — never both.
        if self.realtime_agent_id is not None and self.realtime_agent_definition_id is not None:
            raise ValidationError(
                "A RealtimeChannel may have at most one destination set "
                "(realtime_agent or realtime_agent_definition)."
            )

    def __str__(self):
        return f"{self.name} ({self.channel_type})"

    @property
    def webhook_token(self) -> str:
        return str(self.token)


class TwilioChannel(SoftDeleteFields):
    """
    Twilio-specific settings for a RealtimeChannel.

    One TwilioChannel per RealtimeChannel (OneToOneField).
    The Twilio webhook URL should be configured as:
        POST  /voice/{channel.token}/
        WS    /voice/{channel.token}/stream

    Org scoping lives on the parent `RealtimeChannel` (`channel`), not here
    — `channel` is a mandatory, non-nullable OneToOneField (it IS this
    model's PK), so org visibility is always reachable transitively via
    `channel__org_id` with no risk of hiding rows behind a missing detail
    row (unlike the reverse direction, RealtimeChannel -> TwilioChannel).

    Binned and restored with its channel. The phone number is unique among
    live rows only, so a restore can find it taken (see restore_hooks).
    """

    class Meta:
        db_table = "twilio_channel"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["phone_number"],
                condition=models.Q(active=True),
                name="unique_live_twilio_phone_number",
            ),
        ]

    channel = models.OneToOneField(
        RealtimeChannel,
        on_delete=models.CASCADE,
        related_name="twilio",
        primary_key=True,
    )
    account_sid = models.CharField(max_length=255)
    auth_token_secret = models.ForeignKey(
        "Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="twilio_channels",
    )
    phone_number = models.CharField(
        max_length=50,
        null=True,
        blank=True,
        help_text="E.164 format, e.g. +15551234567",
    )
    webhook_trigger = models.ForeignKey(
        "WebhookTrigger",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="twilio_channels",
    )

    def __str__(self):
        return f"Twilio/{self.phone_number or self.account_sid}"

    def validate_provider(self) -> str | None:
        """Validate that the configured webhook provider is reachable by Twilio.

        Returns an error message string if the provider is not usable, or None
        if the configuration is valid.
        """
        webhook_trigger = self.webhook_trigger
        # A forward FK reads binned rows too: a trigger in the recycle bin counts as none.
        if not webhook_trigger or not webhook_trigger.active or not webhook_trigger.provider_type:
            return "No webhook trigger configured for this channel"

        from tables.services.webhook_reachability import (
            TWILIO_NEEDS_PUBLIC_HTTPS,
            trigger_has_public_https_url,
        )

        if not trigger_has_public_https_url(webhook_trigger):
            return TWILIO_NEEDS_PUBLIC_HTTPS

        return None
