import uuid
from typing import ClassVar

from django.conf import settings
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

# ---------------------------------------------------------------------------
# Generic communication channel models
# ---------------------------------------------------------------------------


class RealtimeChannel(OrgScopedModel, LastEditTrackedModel, EnabledToggleFields, SoftDeleteMixin):
    """
    A named, typed communication channel linked to a RealtimeAgentDefinition.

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
        constraints = [
            # The model moved from tables; the database constraint keeps its name.
            soft_delete_consistency_constraint(
                name="tables_realtimechannel_soft_delete_consistency"
            )
        ]

    name = models.CharField(max_length=250)
    channel_type = models.CharField(
        max_length=50, choices=ChannelType.choices, default=ChannelType.TWILIO
    )
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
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

    def __str__(self):
        return f"{self.name} ({self.channel_type})"

    @property
    def webhook_token(self) -> str:
        return str(self.token)

    @property
    def voice_url(self) -> str | None:
        """The address Twilio calls for this channel, or None when the server has no public address.

        The only place `/voice/<token>` is built. Whether Twilio can reach it is
        `realtime.services.webhook_reachability.twilio_voice_url_error`'s answer.
        """
        if not settings.WEBHOOK_PUBLIC_BASE_URL:
            return None
        return f"{settings.WEBHOOK_PUBLIC_BASE_URL}/voice/{self.token}"


class TwilioChannel(SoftDeleteFields):
    """
    Twilio-specific settings for a RealtimeChannel.

    One TwilioChannel per RealtimeChannel (OneToOneField).
    The address Twilio calls is the parent's `RealtimeChannel.voice_url`
    (`<WEBHOOK_PUBLIC_BASE_URL>/voice/<token>`); the media stream runs on
    `/voice/<token>/stream` on the same host.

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
            # The model moved from tables; the database constraint keeps its name.
            soft_delete_consistency_constraint(name="tables_twiliochannel_soft_delete_consistency"),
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
        "tables.Secret",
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

    def __str__(self):
        return f"Twilio/{self.phone_number or self.account_sid}"
