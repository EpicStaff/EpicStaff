"""Voice endpoints: provider configs, agent voice settings, chats, recordings, channels."""

import math
import uuid

from agents.models import AgentDefinition
from ai_models.repository import CatalogRepository
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Exists, OuterRef
from django.http import Http404
from django_filters.rest_framework import DjangoFilterBackend, FilterSet
from drf_spectacular.utils import extend_schema, extend_schema_view
from rbac.access.action_map import CONTENT_FOLLOWS_ROOT_ACTION_MAP, DEFAULT_ACTION_MAP
from rbac.access.asserts import assert_org_permission
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import (
    DenyPluginCredential,
    HasOrgPermission,
    IsSystemApiKeyAuthenticated,
)
from rbac.access.org_context import OrgContextService
from rbac.authorship import authorship_prefetches
from rbac.models import ApiKey
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import (
    EntityPermissionQuerysetMixin,
    _OptionalOwnerEntityPermissionMixin,
)
from rbac.scoping.fields import resolve_active_org_id
from rbac.scoping.mixins import OrgScopedChildViewSetMixin, OrgScopedViewSetMixin
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ReadOnlyModelViewSet
from src.shared.realtime_voices import load_realtime_voices
from storage_credentials.services.session_credential_service import session_credential_service
from tables.filters import _item_id_filter
from tables.services.run_admission import RunKind, RunSubject, assert_run_admitted
from tables.services.secrets import secret_resolver
from tables.views.mixins import BulkDeleteActionMixin
from tables.views.recycle_bin_mixins import RECYCLE_BIN_ACTION_MAP, RecycleBinActionsMixin
from tables.views.secret_use import SecretUseCheckedViewSetMixin
from user_audit.read_only import not_a_user_change
from utils.logger import logger

from realtime.models import (
    ConversationRecording,
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
    RealtimeChannel,
    RealtimeSessionItem,
    TwilioChannel,
)
from realtime.serializers import (
    ConversationRecordingSerializer,
    ElevenLabsRealtimeConfigSerializer,
    GeminiRealtimeConfigSerializer,
    InitRealtimeSerializer,
    OpenAIRealtimeConfigSerializer,
    RealtimeAgentChatSerializer,
    RealtimeAgentDefinitionSerializer,
    RealtimeChannelInternalSerializer,
    RealtimeChannelSerializer,
    RealtimeSessionItemSerializer,
    TwilioAuthTokenSecretSerializer,
    TwilioChannelSerializer,
)
from realtime.services.realtime_config_delete_service import (
    ElevenLabsRealtimeConfigDeleteService,
    GeminiRealtimeConfigDeleteService,
    OpenAIRealtimeConfigDeleteService,
)
from realtime.services.realtime_service import RealtimeService
from realtime.services.recycle_bin import REALTIME_CHANNEL_BIN
from realtime.services.secret_use import (
    check_elevenlabs_realtime_config_write,
    check_gemini_realtime_config_write,
    check_openai_realtime_config_write,
    check_twilio_channel_write,
)
from realtime.services.twilio_service import TwilioService
from realtime.swagger_schemas.realtime_schemas import (
    ELEVENLABS_REALTIME_CONFIG_BULK_DELETE_POST,
    GEMINI_REALTIME_CONFIG_BULK_DELETE_POST,
    INIT_REALTIME_POST,
    OPENAI_REALTIME_CONFIG_BULK_DELETE_POST,
)
from realtime.swagger_schemas.twilio_schemas import (
    REALTIME_CHANNEL_LOOKUP_BY_TOKEN_GET,
    TWILIO_CHANNEL_PHONE_NUMBERS_GET,
    TWILIO_CONFIGURE_WEBHOOK_POST,
)

realtime_service = RealtimeService()


class RealtimeSessionItemViewSet(OrgScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Realtime session items: conversation payloads, base64 audio included.

    An item follows the agent of its conversation, as the conversation does
    (`RealtimeAgentChatViewSet`): it is served only when the chat with its connection
    key belongs to an agent the caller may View; an item of a hidden agent, or of no
    chat, is not found.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.VOICE
    queryset = RealtimeSessionItem.objects.prefetch_related(*authorship_prefetches(last_edit=False))
    serializer_class = RealtimeSessionItemSerializer

    def get_queryset(self):
        viewable_agents = EntityPermissionResolver.for_request(self.request).accessible(
            kind_for("agent")
        )
        chat_of_a_viewable_agent = RealtimeAgentChat.objects.filter(
            connection_key=OuterRef("connection_key"),
            rt_agent_definition__agent_definition__in=viewable_agents.values("pk"),
        )
        return super().get_queryset().filter(Exists(chat_of_a_viewable_agent))


class RealtimeAgentDefinitionViewSet(
    EntityPermissionQuerysetMixin, OrgScopedChildViewSetMixin, viewsets.ModelViewSet
):
    """The realtime part of an agent follows the agent: reading needs View, any write Edit."""

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.AGENTS
    # Not about flows only: any write to a row that belongs to an item needs Edit on it.
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    entity_permission_kind = "agent"
    entity_permission_root_path = "agent_definition"
    org_filter_path = "agent_definition__org_id"
    queryset = RealtimeAgentDefinition.objects.all()
    serializer_class = RealtimeAgentDefinitionSerializer


class _RealtimeAgentChatFilter(FilterSet):
    rt_agent_definition = _item_id_filter("rt_agent_definition_id")


class RealtimeAgentChatViewSet(
    EntityPermissionQuerysetMixin, OrgScopedChildViewSetMixin, ReadOnlyModelViewSet
):
    """
    ViewSet for reading and deleting RealtimeAgentChat instances.

    Scoped through the chat's realtime agent definition to its agent
    definition's org. Chats whose rt_agent_definition is NULL (orphaned) are
    not visible — acceptable for chat history.

    A chat follows its agent: reading it needs View on the agent, deleting it Edit, and
    a chat of an agent the caller cannot view is not found.
    """

    rbac_resource_type = ResourceType.VOICE
    # Not about flows only: any write to a row that belongs to an item needs Edit on it.
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    entity_permission_kind = "agent"
    entity_permission_root_path = "rt_agent_definition__agent_definition"
    org_filter_path = "rt_agent_definition__agent_definition__org_id"
    queryset = RealtimeAgentChat.objects.all()
    serializer_class = RealtimeAgentChatSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = _RealtimeAgentChatFilter
    permission_classes = [IsAuthenticated, HasOrgPermission]

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.delete()
        return Response({"detail": "Deleted successfully"}, status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=False,
        methods=["post"],
        url_path="end",
        permission_classes=[IsSystemApiKeyAuthenticated],
        uses_organization_context=False,
    )
    @not_a_user_change
    def end(self, request):
        """Mark a RealtimeAgentChat as ended.

        Called server-to-server by the `realtime` service
        (`AgentChatEndClient.end_chat`) once a call or browser chat ends. That caller
        has no logged-in user/org context and identifies the target chat by
        its opaque `connection_key` alone, so this action cannot be scoped
        through `self.get_queryset()` (which requires an active org via
        `OrgContextService`/`X-Organization-Id`) the way `destroy`/`retrieve`
        are.
        """
        from django.utils import timezone

        connection_key = request.data.get("connection_key")
        if not connection_key:
            raise ValidationError({"connection_key": ["This field is required."]}, code="required")

        try:
            chat = RealtimeAgentChat.objects.get(connection_key=connection_key)
        except RealtimeAgentChat.DoesNotExist as error:
            raise NotFound() from error

        # The first end wins: a repeated call must not overwrite the earlier, more
        # accurate duration and reason. Revoking again stays harmless and retries an
        # account whose first revocation failed.
        # The conditional UPDATE makes the check atomic across concurrent calls.
        end_reason = request.data.get("end_reason", RealtimeAgentChat.EndReason.COMPLETED)
        if end_reason not in RealtimeAgentChat.EndReason.values:
            logger.warning(
                "Unknown end_reason {!r} for realtime chat {}; storing 'error'",
                end_reason,
                chat.id,
            )
            end_reason = RealtimeAgentChat.EndReason.ERROR

        try:
            duration_seconds = float(request.data.get("duration_seconds"))
            if not math.isfinite(duration_seconds):
                duration_seconds = None
        except (TypeError, ValueError):
            duration_seconds = None

        try:
            RealtimeAgentChat.objects.filter(pk=chat.pk, ended_at__isnull=True).update(
                ended_at=timezone.now(),
                duration_seconds=duration_seconds,
                end_reason=end_reason,
            )
        except Exception:
            # Revoking the storage account matters more than the metadata.
            logger.exception("Failed to record the end of realtime chat {}", chat.id)
        finally:
            session_credential_service.revoke_for_realtime_chat(chat.id)

        return Response({"detail": "Updated"})


@extend_schema_view(bulk_delete=extend_schema(**OPENAI_REALTIME_CONFIG_BULK_DELETE_POST))
class OpenAIRealtimeConfigViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    BulkDeleteActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = OpenAIRealtimeConfigDeleteService
    secret_use_check = check_openai_realtime_config_write
    queryset = OpenAIRealtimeConfig.objects.prefetch_related(*authorship_prefetches())
    serializer_class = OpenAIRealtimeConfigSerializer


@extend_schema_view(bulk_delete=extend_schema(**ELEVENLABS_REALTIME_CONFIG_BULK_DELETE_POST))
class ElevenLabsRealtimeConfigViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    BulkDeleteActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = ElevenLabsRealtimeConfigDeleteService
    secret_use_check = check_elevenlabs_realtime_config_write
    queryset = ElevenLabsRealtimeConfig.objects.prefetch_related(*authorship_prefetches())
    serializer_class = ElevenLabsRealtimeConfigSerializer


@extend_schema_view(bulk_delete=extend_schema(**GEMINI_REALTIME_CONFIG_BULK_DELETE_POST))
class GeminiRealtimeConfigViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    BulkDeleteActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = GeminiRealtimeConfigDeleteService
    secret_use_check = check_gemini_realtime_config_write
    queryset = GeminiRealtimeConfig.objects.prefetch_related(*authorship_prefetches())
    serializer_class = GeminiRealtimeConfigSerializer


class _RealtimeChannelFilter(FilterSet):
    realtime_agent_definition = _item_id_filter("realtime_agent_definition_id")

    class Meta:
        model = RealtimeChannel
        fields = ["realtime_agent_definition", "channel_type", "is_enabled", "token"]


class RealtimeChannelViewSet(
    _OptionalOwnerEntityPermissionMixin,
    OrgScopedViewSetMixin,
    RecycleBinActionsMixin,
    viewsets.ModelViewSet,
):
    """Voice channels of the active organization.

    A channel that answers as an agent (`realtime_agent_definition`) follows that agent
    (`_OptionalOwnerEntityPermissionMixin`): reading it needs View on the agent, any write
    and a restore from the bin Edit, and a channel of an agent the caller cannot view is
    not found. Pointing a channel at an agent, or at another one, needs Edit on it, and
    the field answers an agent the caller cannot view like a missing one. A channel that
    answers as no agent is decided by the resource-type check alone.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]

    rbac_resource_type = ResourceType.VOICE
    rbac_action_map = {**DEFAULT_ACTION_MAP, **RECYCLE_BIN_ACTION_MAP}
    recycle_bin_resource_key = REALTIME_CHANNEL_BIN
    owner_kind = "agent"
    owner_path = "realtime_agent_definition__agent_definition"

    queryset = RealtimeChannel.objects.select_related("twilio").prefetch_related(
        *authorship_prefetches()
    )
    serializer_class = RealtimeChannelSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = _RealtimeChannelFilter

    @extend_schema(**REALTIME_CHANNEL_LOOKUP_BY_TOKEN_GET)
    @action(
        detail=False,
        methods=["get"],
        url_path="lookup-by-token",
        permission_classes=[IsSystemApiKeyAuthenticated],
        uses_organization_context=False,
    )
    def lookup_by_token(self, request):
        """Resolve a channel by its unique `token`, unscoped by org.

        Used only by the `realtime` service to route an inbound
        Twilio call (POST /voice/{token}) to the right agent — that caller has
        no logged-in user and cannot supply `X-Organization-Id`. The token
        itself (an unguessable UUID) is the lookup/authorization key, so the
        normal `HasOrgPermission` + `OrgScopedViewSetMixin.get_queryset` org
        filter is deliberately bypassed here.

        A found channel still passes run admission in its own organization: a
        refused call answers 409, which the realtime service treats as no
        channel and drops.
        """
        raw_token = request.query_params.get("token")
        if not raw_token:
            raise ValidationError({"token": ["This field is required."]}, code="required")
        try:
            token = uuid.UUID(str(raw_token))
        except (ValueError, AttributeError, TypeError) as error:
            raise NotFound() from error

        channel = (
            RealtimeChannel.enabled_objects.select_related("twilio").filter(token=token).first()
        )
        if channel is None:
            raise NotFound()
        assert_run_admitted(RunSubject(RunKind.VOICE_CHANNEL, channel.pk, channel.org_id))
        return Response(RealtimeChannelInternalSerializer(channel).data)


class TwilioChannelViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedChildViewSetMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    org_filter_path = "channel__org_id"
    secret_use_check = check_twilio_channel_write
    queryset = TwilioChannel.objects.select_related("channel")
    rbac_resource_type = ResourceType.VOICE
    rbac_action_map = {**DEFAULT_ACTION_MAP, "phone_numbers": Permission.READ}
    serializer_class = TwilioChannelSerializer

    def create(self, request, *args, **kwargs):
        channel_id = request.data.get("channel")
        instance = TwilioChannel.objects.filter(channel_id=channel_id).first()
        if instance:
            serializer = self.get_serializer(instance, data=request.data)
            serializer.is_valid(raise_exception=True)
            # The row was found without org scoping: another org's channel must be a
            # 404 before the secret check can answer with anything else.
            self._assert_parent_in_active_org(serializer)
            # Overwriting an existing channel on POST is an update in disguise; the
            # action map only gates CREATE for this view's "create" action.
            assert_org_permission(
                request.user,
                self.get_active_org_id(),
                self.rbac_resource_type,
                Permission.UPDATE,
            )
            self.run_secret_use_check(instance, serializer.validated_data)
            serializer.save()
            return Response(serializer.data, status=status.HTTP_200_OK)
        return super().create(request, *args, **kwargs)

    @extend_schema(**TWILIO_CHANNEL_PHONE_NUMBERS_GET)
    @action(detail=False, methods=["get"], url_path="phone-numbers")
    def phone_numbers(self, request, pk=None):
        """Return the incoming phone numbers of the Twilio account named by `sid`."""

        sid = request.query_params.get("sid")
        auth_token_secret_id = request.query_params.get("auth_token_secret_id")

        missing = [
            name
            for name, value in (("sid", sid), ("auth_token_secret_id", auth_token_secret_id))
            if not value
        ]
        if missing:
            raise ValidationError(
                {name: ["This query parameter is required."] for name in missing}, code="required"
            )

        TwilioService().validate_account_sid(sid)

        # The id is client input: validate it against the active org first, so a
        # foreign or unknown id is a 400 rather than a failed stored-reference
        # resolution (500).
        secret_input = TwilioAuthTokenSecretSerializer(
            data={"auth_token_secret_id": auth_token_secret_id},
            context={"request": request},
        )
        secret_input.is_valid(raise_exception=True)

        auth_token = secret_resolver.resolve(
            secret_id=secret_input.validated_data["auth_token_secret_id"].pk,
            org_id=resolve_active_org_id(request),
            context="TwilioChannel.auth_token",
        )
        numbers = TwilioService().get_phone_numbers(sid, auth_token)

        return Response({"results": numbers})


class _ConversationRecordingFilter(FilterSet):
    rt_agent_chat = _item_id_filter("rt_agent_chat_id")

    class Meta:
        model = ConversationRecording
        fields = ["rt_agent_chat", "recording_type"]


class ConversationRecordingViewSet(
    EntityPermissionQuerysetMixin,
    OrgScopedChildViewSetMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Scoped through the recording's chat -> realtime agent definition to its agent
    definition's org (mirrors RealtimeAgentChatViewSet's scoping). Recordings whose
    chat has no rt_agent_definition (orphaned) are not visible — same accepted
    trade-off as chat history.

    `create` is reserved for the `realtime` service
    (`voice_call_service._post_recording`), authenticated with a `key_type=SYSTEM`
    API key, once a call ends; any other caller gets 403. That caller has no
    `X-Organization-Id` and identifies its target purely by the opaque
    `connection_key`, so the SYSTEM key itself is the authorization check — same
    trust model as `RealtimeAgentChatViewSet.end`. The serializer resolves the
    chat and checks the file.

    For every other action a recording follows the agent of its chat: reading it needs
    View on the agent, deleting it Edit, and a recording of an agent the caller cannot
    view is not found.
    """

    queryset = ConversationRecording.objects.all()
    serializer_class = ConversationRecordingSerializer
    parser_classes = [MultiPartParser, FormParser]
    filter_backends = [DjangoFilterBackend]
    filterset_class = _ConversationRecordingFilter
    rbac_resource_type = ResourceType.VOICE
    # Not about flows only: any write to a row that belongs to an item needs Edit on it.
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    entity_permission_kind = "agent"
    entity_permission_root_path = "rt_agent_chat__rt_agent_definition__agent_definition"
    org_filter_path = "rt_agent_chat__rt_agent_definition__agent_definition__org_id"

    permission_classes = [IsAuthenticated, HasOrgPermission]

    def get_permissions(self):
        # Alone, as IsSystemApiKeyAuthenticated requires: HasOrgPermission needs an
        # active org the realtime service never sends.
        if self.action == "create":
            return [IsSystemApiKeyAuthenticated()]
        return super().get_permissions()

    def perform_create(self, serializer):
        # Skips the mixin's parent-org check: the SYSTEM key has no active org.
        file = serializer.validated_data["file"]
        serializer.save(file_size=file.size, audio_format="wav")


class RealtimeVoicesView(generics.GenericAPIView):
    """Return the voice catalog per realtime provider (`src/shared/realtime_voices.json`)."""

    # The response is the shared catalog, the same for every organization: no DB
    # access, no queryset to scope.
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.VOICE
    action = "retrieve"

    def get(self, request, *args, **kwargs):
        return Response(load_realtime_voices())


class RealtimeModelsView(generics.GenericAPIView):
    """Return the models a voice config of each provider can use, with their defaults.

    Models past their shutdown date are left out.
    """

    # The response is the model catalog, the same for every organization: no DB access,
    # no queryset to scope. Gated like the voice configs, whose form reads it.
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    action = "retrieve"

    def get(self, request, *args, **kwargs):
        catalog = CatalogRepository.default()
        return Response(
            {
                provider: catalog.voice_models(provider).to_dict()
                for provider in catalog.voice_providers()
            }
        )


class InitRealtimeAPIView(APIView):
    # A realtime session is a person's voice conversation; plugins have no part in it.
    permission_classes = [IsAuthenticated, DenyPluginCredential]
    _org_context = OrgContextService()

    @extend_schema(**INIT_REALTIME_POST)
    @not_a_user_change
    def post(self, request):
        logger.info("Received POST request to start a new session.")

        serializer = InitRealtimeSerializer(data=request.data)
        if not serializer.is_valid():
            logger.warning(f"Invalid data received in request: {serializer.errors}")
            raise ValidationError(serializer.errors)

        agent_definition_id = serializer.validated_data["agent_definition_id"]
        config = serializer.validated_data.get("config", {})
        # Visibility only, no behavior change: `config` is the dict that gets
        # setattr-merged onto `RealtimeAgentChatData` in RealtimeService
        # (see realtime_service.py's _apply_config_overrides). connection_key
        # doesn't exist yet at this point, so correlate by
        # agent_definition_id — logged so a future occurrence of a
        # null-org_id (or any other unexpected-field) session can be traced
        # back to exactly what config payload the caller sent.
        logger.info(
            "init-realtime: agent_definition_id={} config={}",
            agent_definition_id,
            config,
        )

        if isinstance(request.auth, ApiKey) and request.auth.key_type == ApiKey.KeyType.SYSTEM:
            # Trusted internal caller (realtime's Twilio MediaStream bridge, see
            # _voice_stream_handler) has no end-user session and therefore no
            # X-Organization-Id to send. It already resolved the agent definition
            # server-side (via RealtimeChannelViewSet.lookup_by_token, itself
            # scoped by the channel's own org), so org is derived here from the
            # definition's own `org` FK instead of requiring a header —
            # same approach as lookup_by_token. This branch never runs for a
            # JWT/user session: request.auth is only an ApiKey instance for
            # API-key-authenticated requests (see ApiKeyAuthentication).
            #
            # Restricted to key_type=SYSTEM:
            # a self-issued key_type=USER ApiKey must NOT hit this bypass — it
            # would let any org member start a realtime session on ANY org's
            # agent (org is derived here from the definition's own row, with no
            # ownership/membership check). A USER-type key instead falls
            # through to the else branch below, which resolves org from
            # X-Organization-Id / the key owner's membership and enforces
            # AGENTS.READ normally — same as a JWT session.
            agent_definition = AgentDefinition.objects.filter(pk=agent_definition_id).first()
            if agent_definition is None:
                raise self._no_such_agent_definition(agent_definition_id)
            org_id = agent_definition.org_id
            # Twilio's MediaStream bridge has no end-user session (see comment
            # above) — created_by/user_id stays None for these sessions.
            user_id = None
        else:
            # Starting a realtime session reads the agent, so it needs View on that
            # agent. An agent outside the active org, or one the caller cannot view,
            # is rejected like a missing id: existence never leaks.
            org_id = self._org_context.resolve(
                request=request, view_kwargs=getattr(self, "kwargs", {})
            )
            assert_org_permission(
                user=request.user,
                org_id=org_id,
                resource_type=ResourceType.AGENTS,
                action=Permission.READ,
            )
            EntityPermissionResolver.for_user(request.user, org_id).assert_can(
                kind_for("agent"),
                [agent_definition_id],
                Permission.READ,
                not_found=self._no_such_agent_definition(agent_definition_id),
            )
            # Browser /chats flow: a real authenticated user (JWT session or
            # USER-type ApiKey) is making this request — attribute the
            # resulting RealtimeSessionItem rows to them via created_by.
            user_id = request.user.id if getattr(request.user, "is_authenticated", False) else None

        assert_run_admitted(RunSubject(RunKind.REALTIME, agent_definition_id, org_id))

        try:
            connection_key = realtime_service.init_realtime_agent_definition(
                agent_definition_id=agent_definition_id,
                config=config,
                user_id=user_id,
                org_id=org_id,
            )
        except Http404 as error:
            # The agent is the caller's own, but it has no realtime part to start.
            raise ValidationError(
                {"agent_definition_id": ["This agent has no realtime configuration."]},
                code="realtime_agent_not_configured",
            ) from error
        except DjangoValidationError as error:
            # The realtime part has no usable provider config: the caller's to fix. The
            # service's text names internal models and ids, so it goes to the log only.
            logger.warning(
                "Realtime agent {} has no usable provider config: {}",
                agent_definition_id,
                error.messages,
            )
            raise ValidationError(
                {"agent_definition_id": ["This agent has no voice provider set up."]},
                code="realtime_agent_not_configured",
            ) from error
        return Response(data={"connection_key": connection_key}, status=status.HTTP_201_CREATED)

    @staticmethod
    def _no_such_agent_definition(agent_definition_id: int) -> ValidationError:
        return ValidationError(
            {"agent_definition_id": f'Invalid pk "{agent_definition_id}" - object does not exist.'}
        )


class TwilioConfigureWebhookView(generics.GenericAPIView):
    """Set the VoiceUrl on a Twilio phone number to the configured voice stream URL.

    Credentials and the target channel are org-owned (RealtimeChannel is an
    OrgScopedModel) — org isolation is enforced in two
    layers here: `HasOrgPermission` checks that the caller's role has
    VOICE:UPDATE permission in their active org (a generic role-bit check,
    with no knowledge of this specific channel), and the manual
    `channel.org_id != active_org_id` check below verifies that the
    *specific* channel resolved by `channel_token` actually belongs to the
    caller's active org. The manual check is not a superadmin gate and must
    stay: a channel belonging to another org (or no channel at all) is
    rejected exactly like a missing token, via the same 404 "Channel not
    found" response, so existence never leaks.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.VOICE
    # Plain GenericAPIView (not router-registered), so DRF never populates
    # view.action — HasOrgPermission needs it declared explicitly. This is a
    # POST-only endpoint that mutates the Twilio webhook config of an
    # existing channel, so it maps to "update" (Permission.UPDATE) in
    # DEFAULT_ACTION_MAP, not "create" (no new resource is created).
    action = "update"

    @extend_schema(**TWILIO_CONFIGURE_WEBHOOK_POST)
    def post(self, request):
        phone_sid = request.data.get("phone_sid")
        channel_token = request.data.get("channel_token")

        webhook_url = TwilioService().configure_webhook(
            phone_sid=phone_sid,
            channel_token=channel_token,
            org_id=resolve_active_org_id(request),
        )

        return Response({"webhook_url": webhook_url})
