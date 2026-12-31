"""The recycle bins of voice channels and voice configs, registered into `tables.services.recycle_bin`."""

import uuid

from rbac.models.enums import ResourceType
from tables.services.recycle_bin.presentation import (
    BinDetail,
    BinPresentation,
    DetailContext,
    DetailField,
)
from tables.services.recycle_bin.registration import BinResource
from tables.services.recycle_bin.sources import RecycleBinSource
from utils.logger import logger

from realtime.exceptions import RestoreNeedsTwilioAuthTokenError, TwilioUnavailableError
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeChannel,
    TwilioChannel,
)
from realtime.services.twilio_service import (
    PhoneNumberClaimRefusal,
    TwilioNoAnswerError,
    TwilioService,
)

# The API strings of the bins (the empty endpoint's `source`, the frontend's
# RecycleBinSourceKey), so they never change.
REALTIME_CHANNEL_BIN = "realtime_channel"
OPENAI_REALTIME_CONFIG_BIN = "openai_realtime_config"
ELEVENLABS_REALTIME_CONFIG_BIN = "elevenlabs_realtime_config"
GEMINI_REALTIME_CONFIG_BIN = "gemini_realtime_config"
# Emptied, and purged for a plugin, after secrets and before webhook triggers.
REALTIME_CHANNEL_BIN_EMPTIES_AFTER = RecycleBinSource.SECRET

_PHONE_NUMBER_UNVERIFIED_ON_RESTORE_MESSAGE = (
    "Could not verify the channel's phone number with Twilio. Try the restore again later."
)


def drop_unavailable_phone_number(channel: RealtimeChannel, batch: uuid.UUID) -> None:
    """Bring the channel back without its phone number unless the number is still its own.

    Follows the order of `TwilioService.claim_phone_number`: ownership is proven
    first, with the channel's own Twilio account, whether or not a live channel holds
    the number, so whether a restore asks Twilio says nothing about another
    organization's numbers. A number the account no longer has, or can't prove
    (credentials rejected, token deleted for good, malformed SID), is dropped, so a
    restore can't bring back a number nobody proved. Only a proven number is then
    checked against the live channels: one a live channel took meanwhile is dropped
    too, because a restore never takes a number from a live channel; only a save that
    proves ownership does. Runs inside the restore's transaction, so the Twilio call
    holds the binned channel's row lock: only a restore or purge of this same item
    waits on it.

    Raises:
        RestoreNeedsTwilioAuthTokenError: The auth token is linked but can't be read
            (binned, or not decryptable). A binned token restored first could still prove
            the number, so the number isn't dropped: the restore fails and the channel
            stays in the bin with it.
        TwilioUnavailableError: Twilio gave no answer. The restore fails and the channel
            stays in the bin with its number, so a later restore can still prove it.
    """
    binned = (
        TwilioChannel.all_objects.select_related("channel")
        .filter(channel_id=channel.pk, soft_delete_batch=batch)
        .first()
    )
    if binned is None or not binned.phone_number:
        return
    try:
        refusal = TwilioService().stored_number_refusal(binned)
    except TwilioNoAnswerError as error:
        raise TwilioUnavailableError(_PHONE_NUMBER_UNVERIFIED_ON_RESTORE_MESSAGE) from error
    if refusal is PhoneNumberClaimRefusal.AUTH_TOKEN_UNAVAILABLE:
        raise RestoreNeedsTwilioAuthTokenError()
    if refusal is not None:
        logger.info(
            "Restoring channel {channel_id} without its phone number: its Twilio account "
            "could not prove it ({refusal})",
            channel_id=channel.pk,
            refusal=refusal.value,
        )
    elif TwilioChannel.objects.filter(phone_number=binned.phone_number).exists():
        logger.info(
            "Restoring channel {channel_id} without its phone number: a live channel holds it",
            channel_id=channel.pk,
        )
    else:
        return
    TwilioChannel.all_objects.filter(pk=binned.pk).update(phone_number=None)


def voice_channel_details(ids: list[int], context: DetailContext) -> dict[int, list[BinDetail]]:
    """One notice per channel about what its restore leaves out or checks.

    Deleting an agent clears the channel's link to it, so a channel can come
    back with no agent. A phone number is checked by the restore itself
    (`drop_unavailable_phone_number`): with the channel's Twilio account
    first, then against the live channels. The bin only says the check will happen,
    in the same words whether or not the number is taken: a number is unique among the
    live channels of every organization, so naming it taken would tell the caller
    whether another org holds it.
    """
    # twilio__ joins through the base manager, so it reaches the binned Twilio rows.
    rows = list(
        RealtimeChannel.all_objects.filter(pk__in=ids).values_list(
            "pk",
            "realtime_agent_definition_id",
            "twilio__phone_number",
        )
    )
    details: dict[int, list[BinDetail]] = {}
    for channel_id, agent_definition_id, number in rows:
        notices = []
        if agent_definition_id is None:
            notices.append(
                "Without an agent: it won't answer calls until you pick one in Settings."
            )
        # One notice whether or not a live channel holds the number: the holder may be
        # a channel of another organization.
        if number:
            notices.append(f"Its phone number {number} is checked on restore.")
        if notices:
            details[channel_id] = [
                BinDetail(label="Comes back", value=" ".join(notices), format="notice")
            ]
    return details


REALTIME_CHANNEL_BIN_RESOURCE = BinResource(
    RealtimeChannel,
    "name",
    "org",
    ResourceType.VOICE,
    unique_names=False,
    before_restore=drop_unavailable_phone_number,
)


REALTIME_CHANNEL_BIN_PRESENTATION = BinPresentation(
    detail_fields=(
        DetailField("Phone number", ("twilio__phone_number",)),
        DetailField("Account SID", ("twilio__account_sid",)),
        DetailField(
            "Agent",
            ("realtime_agent_definition__agent_definition__name",),
            names=ResourceType.AGENTS,
        ),
    ),
    extra_details=voice_channel_details,
)


def _voice_config_presentation(provider_label: str) -> BinPresentation:
    def provider_details(ids: list[int], context: DetailContext) -> dict[int, list[BinDetail]]:
        # Each provider has its own model, so no column names it.
        return {config_id: [BinDetail(label="Provider", value=provider_label)] for config_id in ids}

    return BinPresentation(
        detail_fields=(DetailField("Model", ("model_name",)),), extra_details=provider_details
    )


# (key, resource, presentation, the bin emptied just before it), in registration order.
VOICE_CONFIG_BINS: tuple[tuple[str, BinResource, BinPresentation, str], ...] = (
    (
        OPENAI_REALTIME_CONFIG_BIN,
        BinResource(OpenAIRealtimeConfig, "custom_name", "org", ResourceType.LLM_CONFIGS),
        _voice_config_presentation("OpenAI"),
        RecycleBinSource.EMBEDDING_CONFIG,
    ),
    (
        ELEVENLABS_REALTIME_CONFIG_BIN,
        BinResource(ElevenLabsRealtimeConfig, "custom_name", "org", ResourceType.LLM_CONFIGS),
        _voice_config_presentation("ElevenLabs"),
        OPENAI_REALTIME_CONFIG_BIN,
    ),
    (
        GEMINI_REALTIME_CONFIG_BIN,
        BinResource(GeminiRealtimeConfig, "custom_name", "org", ResourceType.LLM_CONFIGS),
        _voice_config_presentation("Gemini"),
        ELEVENLABS_REALTIME_CONFIG_BIN,
    ),
)
