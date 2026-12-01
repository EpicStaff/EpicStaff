from __future__ import annotations

"""
Views for the Flow Assistant feature.

Non-streaming endpoints: DRF APIView.
Streaming endpoint: SSEMixin (Django View) with ticket auth.

Every DRF view refuses plugin credentials: conversations belong to a person,
and the stream's ticket is issued only by these views.
"""

import contextlib

from asgiref.sync import async_to_sync, sync_to_async
from django.db.models import Count, F
from django.http import Http404
from django.utils import timezone
from rbac.access.asserts import assert_org_permission
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import DenyApiKeyAuth, DenyPluginCredential, IsSuperadmin
from rbac.access.org_context import OrgContextService
from rbac.access.principals import user_api_key_org_id
from rbac.identity.tickets import sse_ticket_service
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.fields import resolve_active_org_id
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from src.shared.models import UserAction
from tables.exceptions import LLMConfigInvalidError, LLMConfigMissingError
from tables.models.flow_assistant_models import FlowAssistantConversation
from tables.models.graph_models import Graph
from tables.serializers.flow_assistant_serializers import (
    AuditConversationSerializer,
    FlowAssistantConversationSerializer,
    FlowAssistantSerializer,
    SendMessageSerializer,
    SessionSummarySerializer,
    StartConversationSerializer,
)
from tables.services.flow_assistant import (
    FlowAssistantService,
    build_node_index,
)
from tables.services.flow_assistant.conversation_access import get_streamable_conversation
from tables.services.flow_assistant.helpers import request_cancel
from tables.services.flow_assistant.stream_serializer import serialize_stream_event
from tables.services.llm_clients import (
    TOOL_USE_FAILED_CODE,
    USER_VISIBLE_PROVIDER_ERROR_CODES,
    LLMProviderError,
    LLMTimeoutError,
)
from tables.services.secrets import SecretResolutionError
from tables.utils.mixins import SSEMixin
from user_audit.context import mark_request_handled
from user_audit.read_only import not_a_user_change
from user_audit.recorder import record_user_action
from utils.logger import logger
from utils.pagination import DefaultLimitOffsetPagination

_FLOW = kind_for("flow")


def _get_graph_in_org_or_404(request, graph_id: int, action: Permission = Permission.READ) -> Graph:
    """Return the flow `graph_id` of the active org when the caller holds `action` on it.

    A flow the caller cannot view is not found, like a missing one or one of another org.

    Raises:
        Http404: No such flow the caller may view.
        EntityPermissionDeniedError: The caller can view the flow and lacks `action` on it.
    """
    EntityPermissionResolver.for_request(request).assert_can(
        _FLOW, [graph_id], action, not_found=Http404(f"Graph {graph_id} not found.")
    )
    return Graph.objects.get(pk=graph_id)


def _get_conversation_or_404(graph_id: int, conversation_id: int, user):
    """Return the conversation of `user`, raising 404 / 403 as appropriate.

    A soft-deleted conversation is not found; another user's conversation is refused.
    """
    try:
        conv = (
            FlowAssistantConversation.objects.select_related(
                "flow_assistant__graph",
                "flow_assistant__llm_config__model__llm_provider",
            )
            .prefetch_related("message_rows")
            .get(
                pk=conversation_id,
                flow_assistant__graph_id=graph_id,
            )
        )
    except FlowAssistantConversation.DoesNotExist as e:
        raise Http404(f"Conversation {conversation_id} not found.") from e

    if conv.user_id != user.pk:
        raise PermissionDenied("You do not have permission to access this conversation.")
    if conv.deleted_at is not None:
        raise Http404(f"Conversation {conversation_id} not found.")

    return conv


# ── Config endpoints ──────────────────────────────────────────────────────────


class FlowAssistantConfigView(APIView):
    """
    GET   /api/flow-assistants/<graph_id>/   — fetch config + system prompt preview
    PATCH /api/flow-assistants/<graph_id>/   — update llm_config
    """

    permission_classes = [IsAuthenticated, DenyPluginCredential]
    _org_service = OrgContextService()

    def get(self, request, graph_id: int):
        org_id = self._org_service.resolve(request=request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=ResourceType.FLOWS,
            action=Permission.READ,
        )
        _get_graph_in_org_or_404(request, graph_id)
        service = FlowAssistantService()
        assistant = service.get_or_create(graph_id)

        serializer = FlowAssistantSerializer(instance=assistant, context={"request": request})
        return Response(serializer.data)

    def patch(self, request, graph_id: int):
        org_id = resolve_active_org_id(request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=ResourceType.FLOWS,
            action=Permission.UPDATE,
        )
        graph = _get_graph_in_org_or_404(request, graph_id, Permission.UPDATE)
        service = FlowAssistantService()
        assistant = service.get_or_create(graph_id)
        llm_config_before = assistant.llm_config_id

        serializer = FlowAssistantSerializer(
            instance=assistant,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        # The assistant has no name of its own: its settings are recorded on the flow.
        if assistant.llm_config_id != llm_config_before:
            record_user_action(action=UserAction.UPDATED, org_id=org_id, target=graph)
        else:
            mark_request_handled()
        return Response(serializer.data)


# ── Conversation list / start endpoint ────────────────────────────────────────


class FlowAssistantConversationsView(APIView):
    """
    GET  /api/flow-assistants/<graph_id>/conversations/ — list user's sessions
    POST /api/flow-assistants/<graph_id>/conversations/ — start a new conversation
    """

    permission_classes = [IsAuthenticated, DenyPluginCredential]

    def get(self, request, graph_id: int):
        org_id = resolve_active_org_id(request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=ResourceType.FLOWS,
            action=Permission.READ,
        )
        _get_graph_in_org_or_404(request, graph_id)

        queryset = (
            FlowAssistantConversation.objects.filter(
                flow_assistant__graph_id=graph_id,
                user=request.user,
                deleted_at__isnull=True,
            )
            .annotate(message_count=Count("message_rows"))
            .order_by("-last_message_at")
        )

        paginator = DefaultLimitOffsetPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        serializer = SessionSummarySerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    @not_a_user_change
    def post(self, request, graph_id: int):
        org_id = resolve_active_org_id(request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=ResourceType.FLOWS,
            action=Permission.READ,
        )
        _get_graph_in_org_or_404(request, graph_id)
        StartConversationSerializer(data=request.data).is_valid(raise_exception=True)

        service = FlowAssistantService()
        assistant = service.get_or_create(graph_id)
        conversation = service.start_conversation(assistant, request.user)
        return Response(
            {"conversation_id": conversation.pk},
            status=status.HTTP_201_CREATED,
        )


# ── Single conversation endpoint ──────────────────────────────────────────────


class FlowAssistantConversationView(APIView):
    """
    GET    /api/flow-assistants/<graph_id>/conversations/<conversation_id>/
    DELETE /api/flow-assistants/<graph_id>/conversations/<conversation_id>/
    """

    permission_classes = [IsAuthenticated, DenyPluginCredential]

    def get(self, request, graph_id: int, conversation_id: int):
        org_id = resolve_active_org_id(request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=ResourceType.FLOWS,
            action=Permission.READ,
        )
        _get_graph_in_org_or_404(request, graph_id)
        conversation = _get_conversation_or_404(graph_id, conversation_id, request.user)
        serializer = FlowAssistantConversationSerializer(conversation)
        return Response(serializer.data)

    @not_a_user_change
    def delete(self, request, graph_id: int, conversation_id: int):
        org_id = resolve_active_org_id(request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=ResourceType.FLOWS,
            action=Permission.READ,
        )
        _get_graph_in_org_or_404(request, graph_id)
        conversation = _get_conversation_or_404(graph_id, conversation_id, request.user)
        conversation.deleted_at = timezone.now()
        conversation.save(update_fields=["deleted_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Send message endpoint ─────────────────────────────────────────────────────


class FlowAssistantSendMessageView(APIView):
    """POST /api/flow-assistants/<graph_id>/conversations/<conversation_id>/messages/"""

    # By design, Flows READ is enough and there is no per-user or per-org throttle here.
    # The flow assistant is read-only, so a Flows READ user may use it. Each message spends
    # the organization's LLM key: that cost stays inside the organization and no data
    # leaves it. A limit on LLM spend belongs to one org-wide LLM budget, which the team
    # has deferred. It is not a per-endpoint throttle. The decision-table `explain` action
    # follows the same decision. Do not report the missing throttle as a defect.
    permission_classes = [IsAuthenticated, DenyPluginCredential]

    @not_a_user_change
    def post(self, request, graph_id: int, conversation_id: int):
        org_id = resolve_active_org_id(request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=ResourceType.FLOWS,
            action=Permission.READ,
        )
        _get_graph_in_org_or_404(request, graph_id)
        conversation = _get_conversation_or_404(graph_id, conversation_id, request.user)

        serializer = SendMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        message = serializer.validated_data["message"]

        service = FlowAssistantService()
        # Refused before the message is stored, so a refused turn leaves nothing to answer.
        service.assert_reply_admitted(conversation.flow_assistant, org_id)
        service.append_user_message(conversation, message)
        service.apply_title_if_missing(conversation, message)

        ticket, _ttl = sse_ticket_service.issue(
            request.user, api_key_org_id=user_api_key_org_id(request)
        )
        stream_url = request.build_absolute_uri(
            f"/api/flow-assistants/{graph_id}/conversations/{conversation_id}/stream/"
            f"?ticket={ticket}"
        )
        return Response({"stream_url": stream_url}, status=status.HTTP_200_OK)


# ── SSE streaming endpoint ────────────────────────────────────────────────────


def _provider_error_detail(error: LLMProviderError) -> str:
    source = f"{error.provider}: {error.code}" if error.code else error.provider
    if error.code not in USER_VISIBLE_PROVIDER_ERROR_CODES:
        return (
            f"The model provider rejected the request ({source}). "
            "Check the LLM configuration or contact an admin."
        )
    detail = f"The model provider returned an error ({source}): {error.message}"
    # Only this provider failure is random; retrying anything else repeats it.
    return f"{detail} Try again." if error.code == TOOL_USE_FAILED_CODE else detail


class FlowAssistantStreamView(SSEMixin):
    """
    GET /api/flow-assistants/<graph_id>/conversations/<conversation_id>/stream/?ticket=...

    Streams LLM events for the last user message in the conversation.
    Authentication is via a one-shot SSE ticket (consumed on first use).
    """

    async def authorize(self, request, *args, **kwargs):
        """Refuse unless the ticket user owns the conversation and holds FLOWS READ in its org,
        and the reply is admitted (`FlowAssistantService.assert_reply_admitted`).

        Runs before the stream opens, so a refused caller never starts an LLM reply.
        Keeps the conversation in ``self.conversation`` for `get_live_updates()`.
        Returns a JSON error response on denial, else None.
        """
        try:
            self.conversation = await sync_to_async(get_streamable_conversation)(
                self.user,
                self.kwargs["graph_id"],
                self.kwargs["conversation_id"],
                api_key_org_id=self.api_key_org_id,
            )
            # Asked again here, not only when the message was sent: this is where the model is
            # called, and the plugin may have been suspended since.
            await sync_to_async(FlowAssistantService().assert_reply_admitted)(
                self.conversation.flow_assistant, self.conversation.flow_assistant.graph.org_id
            )
        except APIException as exc:
            return self.refuse(exc)
        return None

    async def get_initial_data(self):
        # No initial data — the stream starts with the LLM reply
        return
        yield  # make this an async generator

    async def get_live_updates(self, pubsub):
        """
        Iterates FlowAssistantService.stream_reply and yields SSE events.
        The pubsub parameter is ignored (we use an in-process async iterator).
        """
        graph_id = self.kwargs["graph_id"]
        conversation = self.conversation

        # Find the last user message to use as the prompt for this turn.
        last_user_row = await sync_to_async(
            lambda: conversation.message_rows.filter(role="user").order_by("-message_index").first()
        )()
        last_user_message = last_user_row.content if last_user_row else ""

        if not last_user_message:
            await self.release_database_connection_before_error()
            yield {
                "event": "error",
                "data": {"type": "error", "detail": "No pending user message found."},
            }
            return

        # Build node index once for enriching tool_call SSE events.
        node_index = await sync_to_async(build_node_index)(graph_id)

        service = FlowAssistantService()

        try:
            async for event in service.stream_reply(conversation, last_user_message):
                result = await serialize_stream_event(
                    event, graph_id=graph_id, node_index=node_index
                )
                if result is None:
                    logger.warning(
                        "FlowAssistant stream: unknown event type {!r}, skipping",
                        getattr(event, "type", None),
                    )
                    continue
                sse_event, terminate = result
                yield sse_event
                if terminate:
                    return

        except (LLMConfigMissingError, LLMConfigInvalidError, SecretResolutionError) as exc:
            logger.warning("FlowAssistant stream error ({}): {}", type(exc).__name__, exc)
            error_detail = str(exc)
        except LLMProviderError as exc:
            logger.warning("FlowAssistant stream provider error: {}", exc)
            error_detail = _provider_error_detail(exc)
        except LLMTimeoutError as exc:
            logger.warning("FlowAssistant stream timed out: {}", exc)
            error_detail = "The model did not answer in time. Try again or choose a faster model."
        except Exception as exc:
            logger.exception("Unexpected error in FlowAssistantStreamView: {}", exc)
            error_detail = "Unexpected error."
        else:
            return
        await self.release_database_connection_before_error()
        yield {"event": "error", "data": {"type": "error", "detail": error_detail}}


# ── Audit endpoint ────────────────────────────────────────────────────────────


class FlowAssistantAuditView(APIView):
    """
    GET /api/flow-assistants/audit/conversations/

    Superadmin-only paginated audit log of all conversations.

    Query params (all optional):
      organization_id       int   — filter by the org of the conversation's flow
      user_id               int   — filter by the conversation's owner
      from                  str   — ISO 8601 lower bound on started_at
      to                    str   — ISO 8601 upper bound on started_at
      include_deleted       bool  — include soft-deleted rows (default false)
    """

    permission_classes = [IsAuthenticated, DenyApiKeyAuth, IsSuperadmin]
    uses_organization_context = False
    pagination_class = DefaultLimitOffsetPagination

    def get(self, request):
        from django.utils.dateparse import parse_datetime

        queryset = (
            FlowAssistantConversation.objects.select_related("user")
            .annotate(
                message_count=Count("message_rows"),
                # Only these two are read; joining the whole Graph would load its canvas JSON.
                organization_id=F("flow_assistant__graph__org_id"),
                organization_name=F("flow_assistant__graph__org__name"),
            )
            .order_by("-last_message_at")
        )

        org_id = request.query_params.get("organization_id")
        if org_id is not None:
            with contextlib.suppress(ValueError):
                queryset = queryset.filter(flow_assistant__graph__org_id=int(org_id))

        user_id = request.query_params.get("user_id")
        if user_id is not None:
            with contextlib.suppress(ValueError):
                queryset = queryset.filter(user_id=int(user_id))

        from_param = request.query_params.get("from")
        if from_param:
            parsed = parse_datetime(from_param)
            if parsed:
                queryset = queryset.filter(started_at__gte=parsed)

        to_param = request.query_params.get("to")
        if to_param:
            parsed = parse_datetime(to_param)
            if parsed:
                queryset = queryset.filter(started_at__lte=parsed)

        include_deleted = request.query_params.get("include_deleted", "false").lower()
        if include_deleted not in ("true", "1", "yes"):
            queryset = queryset.filter(deleted_at__isnull=True)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request, view=self)
        serializer = AuditConversationSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)


# ── Cancel endpoint ───────────────────────────────────────────────────────────


class FlowAssistantCancelView(APIView):
    """
    POST /api/flow-assistants/<graph_id>/conversations/<conversation_id>/cancel/

    Sets a short-lived Redis flag that causes the in-progress stream_reply
    generator to interrupt at its next cancel checkpoint, persist any partial
    assistant content, and return a done event with interrupted=True.
    """

    permission_classes = [IsAuthenticated, DenyPluginCredential]

    @not_a_user_change
    def post(self, request, graph_id: int, conversation_id: int):
        org_id = resolve_active_org_id(request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=ResourceType.FLOWS,
            action=Permission.READ,
        )
        conv = FlowAssistantConversation.objects.filter(
            pk=conversation_id,
            user=request.user,
            flow_assistant__graph_id=graph_id,
            flow_assistant__graph__org_id=org_id,
            # A conversation of a flow the caller cannot view is not found, like a missing one.
            flow_assistant__graph__in=EntityPermissionResolver.for_request(request)
            .accessible(_FLOW)
            .values("pk"),
            deleted_at__isnull=True,
        ).first()
        if conv is None:
            return Response({"detail": "Conversation not found."}, status=404)
        async_to_sync(request_cancel)(conv.id)
        return Response({"cancelled": True}, status=status.HTTP_202_ACCEPTED)
