import base64
import time
from collections import defaultdict
from typing import ClassVar

from agents.models import AgentDefinition
from ai_models.serializers.default_config_serializers import DefaultModelsSerializer
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_view
from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.asserts import assert_org_permission
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import (
    DenyPluginCredential,
    HasOrgPermission,
)
from rbac.access.org_context import OrgContextService
from rbac.access.principals import user_api_key_org_id
from rbac.models import ApiKey
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import EntityPermissionQuerysetMixin
from rbac.scoping.fields import resolve_active_org_id
from rbac.scoping.mixins import (
    OrgScopedChildViewSetMixin,
    OrgScopedServiceViewSetMixin,
)
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import APIView
from src.shared.bench_log import BENCH_LEVEL
from src.shared.enums.knowledge_new import RAGStrategy
from src.shared.models import UserAction
from tables.clients import KnowledgeClient
from tables.clients.errors import ClientResourceNotFoundError
from tables.exceptions import (
    CodeRunTargetNotFoundError,
    DocumentConfigNotFoundException,
    InvalidChunkParametersException,
)
from tables.filters import SessionFilter
from tables.models import (
    PythonCode,
    PythonCodeTool,
    Session,
    SessionStorageFile,
    SessionWarningMessage,
    TransferJob,
)
from tables.models.graph_models import (
    GraphSessionMessage,
    PythonNode,
)
from tables.models.knowledge_models import GraphRag, NaiveRag
from tables.serializers.model_serializers import (
    SessionLightSerializer,
    SessionSerializer,
    TelegramTriggerNodeDataFieldsSerializer,
)
from tables.serializers.quickstart_serializers import (
    QuickstartConfigSerializer,
    QuickstartSerializer,
    QuickstartStatusSerializer,
)
from tables.serializers.serializers import (
    BulkIdsSerializer,
    InitRealtimeSerializer,
    NotifyEmailSerializer,
    ProcessRagIndexingEstimateSerializer,
    ProcessRagIndexingSerializer,
    RunPythonCodeSerializer,
    RunSessionSerializer,
    SessionTestRunSerializer,
)
from tables.serializers.storage_serializers import SessionOutputFileSerializer
from tables.serializers.transfer_job_serializers import (
    SESSION_EXPORT_MAX_IDS,
    SessionExportJobCreateSerializer,
)
from tables.services.code_run_targets import CODE_RUN_TARGETS
from tables.services.converter_service import ConverterService
from tables.services.delete_services.base_delete_service import _ItemDeleteRule
from tables.services.knowledge_services.collection_last_edit import record_rag_change
from tables.services.knowledge_services.indexing_service import IndexingService
from tables.services.knowledge_services.naive_rag_service import NaiveRagService
from tables.services.notification_email_sender import NotificationEmailSender
from tables.services.quickstart_service import QuickstartService
from tables.services.realtime_service import RealtimeService
from tables.services.redis_service import RedisService
from tables.services.run_admission import (
    RunAdmissionRefusedError,
    RunKind,
    RunSubject,
    assert_run_admitted,
)
from tables.services.run_python_code_service import RunPythonCodeService
from tables.services.secrets import SecretResolver
from tables.services.secrets.pinned_principal_rules import (
    assert_may_resolve_markers,
    pinned_principal_of_user,
)
from tables.services.secrets.request_actor import actor_from_request
from tables.services.secrets.secret_resolver import extract_secret_marker_names
from tables.services.secrets.secret_use_checks import check_quickstart
from tables.services.session_access import (
    assert_parent_session_in_org,
    get_accessible_session,
    get_runnable_graph,
)
from tables.services.session_export_selection import select_sessions_to_export
from tables.services.session_manager_service import SessionManagerService
from tables.services.transfer_jobs.export_definitions import export_definition
from tables.services.trigger_nodes import (
    _PYTHON_CODE_HOLDER_FLOW_PATHS,
    _flow_ids_holding_python_code,
    trigger_node_owns_python_code,
)
from tables.services.trigger_spec import TriggerSpec
from tables.services.trigger_test_run.registry import TEST_RUN_STRATEGIES
from tables.services.trigger_test_run.service import SessionTestRunService
from tables.swagger_schemas.default_config_schemas import (
    QUICKSTART_APPLY_POST,
    QUICKSTART_GET,
    QUICKSTART_POST,
)
from tables.swagger_schemas.knowledge_schemas.naive_rag_schemas import (
    CANCEL_RAG_INDEXING_DELETE,
    PROCESS_RAG_INDEXING_POST,
)
from tables.swagger_schemas.python_code_schemas import RUN_PYTHON_CODE_POST
from tables.swagger_schemas.python_node_test_mode_schema import (
    LAST_TEST_INPUT_SWAGGER as _LAST_TEST_INPUT_SWAGGER,
)
from tables.swagger_schemas.realtime_schemas import INIT_REALTIME_POST
from tables.swagger_schemas.sessions_schema import (
    GET_UPDATES_GET,
    RUN_SESSION_POST,
    RUN_SESSION_TEST_POST,
    SESSION_BULK_DELETE_POST,
    SESSION_DESTROY_DELETE,
    SESSION_LIST_GET,
    SESSION_OUTPUT_FILES_GET,
    SESSION_RETRIEVE_GET,
    SESSION_STATUSES_GET,
    SESSION_WARNINGS_GET,
    STOP_SESSION_POST,
)
from tables.swagger_schemas.telegram_schemas import (
    TELEGRAM_TRIGGER_AVAILABLE_FIELDS_GET,
)
from tables.throttles import NotifyEmailThrottle
from tables.utils.telegram_fields import load_telegram_trigger_fields
from tables.views.mixins import ExportJobActionMixin
from user_audit.context import mark_request_handled
from user_audit.read_only import not_a_user_change, reads_only
from user_audit.recorder import record_user_action
from utils.graph_utils import runtime_node_name
from utils.logger import logger

MAX_TOTAL_FILE_SIZE = 15 * 1024 * 1024  # 15MB

redis_service = RedisService()
# TODO: fix. Do we need init converter_service here? Instance is not used.
converter_service = ConverterService()
session_manager_service = SessionManagerService()
session_test_run_service = SessionTestRunService(session_manager_service=session_manager_service)
run_python_code_service = RunPythonCodeService()
realtime_service = RealtimeService()
quickstart_service = QuickstartService()
notification_email_sender = NotificationEmailSender()


@extend_schema_view(
    retrieve=extend_schema(**SESSION_RETRIEVE_GET),
    destroy=extend_schema(**SESSION_DESTROY_DELETE),
    export_jobs=extend_schema(
        request=SessionExportJobCreateSerializer,
        description=(
            "Queue an export of sessions with their messages (those of nested "
            "sub-sessions included): the sessions in `ids`, or else every top-level "
            "session matching the filters. The job's archive holds `sessions.json` or "
            f"`sessions.csv`. At most {SESSION_EXPORT_MAX_IDS} sessions: more ids, or "
            "filters matching more, are a 400 (`too_many_sessions`); filters matching "
            "none are a 404."
        ),
    ),
)
class SessionViewSet(
    EntityPermissionQuerysetMixin,
    OrgScopedChildViewSetMixin,
    ExportJobActionMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    API endpoints for managing session objects.

    Supports listing, retrieving, deleting sessions,
    bulk deletion, and reporting aggregated status counts.

    Sessions are executions of a flow, so they are scoped as children of the
    graph (FLOWS) and follow it: a session of a flow the caller cannot view is not
    found. View/status -> READ on the flow, export_jobs -> EXPORT, delete -> UPDATE on
    the flow (a session is the flow's content).
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        "destroy": Permission.UPDATE,
        "export_jobs": Permission.EXPORT,
        "statuses": Permission.READ,
        "bulk_delete": Permission.UPDATE,
        "get_session_warnings": Permission.READ,
        "output_files": Permission.READ,
    }
    org_filter_path = "graph__org_id"
    entity_permission_kind = "flow"
    entity_permission_root_path = "graph"
    queryset = Session.objects.visible()
    serializer_class = SessionSerializer
    filter_backends = [DjangoFilterBackend, filters.OrderingFilter]
    export_job_definition = export_definition(TransferJob.MainEntity.SESSION)
    export_job_request_serializer_class = SessionExportJobCreateSerializer

    filterset_class = SessionFilter
    ordering_fields = [
        "created_at",
        "finished_at",
        "status",
        "status_updated_at",
        "id",
    ]  # allowed fields
    ordering = ["-created_at", "id"]  # default ordering

    @extend_schema(**SESSION_LIST_GET)
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def get_serializer_class(self):
        detailed = self.request.query_params.get("detailed", "true").lower()
        if detailed == "false":
            return SessionLightSerializer
        return SessionSerializer

    def get_queryset(self):
        qs = (
            super()
            .get_queryset()
            .select_related(
                "graph", "trigger__triggered_by_session__graph", "principal", "callback"
            )
            # The trigger only names the starting session's flow.
            .defer(
                "trigger__triggered_by_session__variables",
                "trigger__triggered_by_session__status_data",
                "trigger__triggered_by_session__token_usage",
                "trigger__triggered_by_session__graph__description",
                "trigger__triggered_by_session__graph__metadata",
            )
        )
        detailed = self.request.query_params.get("detailed", "true").lower()

        if detailed == "false":
            qs = qs.annotate(
                has_output_files=Exists(
                    SessionStorageFile.objects.filter(session_id=OuterRef("pk"))
                )
            )

        return qs

    def export_job_data(self, validated_data: dict) -> dict:
        if "ids" in validated_data:
            return validated_data
        filters = {key: value for key, value in validated_data.items() if key != "export_format"}
        # A flow named by `graph_id` is chosen as a whole: View finds it, and the job then
        # needs Export on it. Without one, the sessions of every flow the caller may
        # export match, and no other.
        chosen_action = Permission.READ if "graph_id" in filters else Permission.EXPORT
        return {
            "ids": select_sessions_to_export(
                self.get_active_org_id(),
                filters,
                limit=SESSION_EXPORT_MAX_IDS,
                _flows=self.get_entity_permission_resolver().accessible(
                    kind_for(self.entity_permission_kind), chosen_action
                ),
            ),
            "export_format": validated_data["export_format"],
        }

    @extend_schema(**SESSION_STATUSES_GET)
    @action(detail=False, methods=["GET"])
    def statuses(self, request):
        queryset = self.get_queryset()

        # Apply filters
        for backend in list(self.filter_backends):
            queryset = backend().filter_queryset(request, queryset, self)

        queryset = queryset.values("graph_id", "status").annotate(count=Count("status"))
        data = defaultdict(lambda: defaultdict(int))
        for row in queryset:
            data[row["graph_id"]][row["status"]] = row["count"]

        return Response(data)

    @extend_schema(**SESSION_BULK_DELETE_POST)
    @action(detail=False, methods=["post"], url_path="bulk_delete")
    def bulk_delete(self, request):
        body = BulkIdsSerializer(data=request.data)
        if not body.is_valid():
            return Response({"detail": body.error_message}, status=status.HTTP_400_BAD_REQUEST)
        ids = body.validated_data["ids"]

        # Count the requested sessions before deleting: delete() also counts the
        # sub-sessions removed by the parent_session cascade. The row lock keeps a
        # concurrent delete from removing a selected session before ours runs, so
        # the count matches what this request deleted.
        org_id = self.get_active_org_id()
        # Each deleted session records itself; a request that deleted none records nothing.
        mark_request_handled()
        # A session follows its flow: one of a flow the caller cannot view is skipped like
        # a missing one, and deleting one edits its flow's content, all or nothing.
        delete_rule = _ItemDeleteRule(
            self.get_entity_permission_resolver(),
            kind_for(self.entity_permission_kind),
            root_path=self.entity_permission_root_path,
        )
        with transaction.atomic():
            owned_sessions = list(
                delete_rule.viewable(Session.objects.visible_in_org(org_id))
                .select_for_update(of=("self",))
                .filter(id__in=ids)
                .select_related("graph")
                # Only what the record names: a session's JSON columns can be large.
                .only("id", "graph__name")
                .order_by("id")
            )
            delete_rule.assert_may_delete(owned_sessions)
            for session in owned_sessions:
                record_user_action(action=UserAction.DELETED, org_id=org_id, target=session)
            Session.objects.filter(id__in=[session.id for session in owned_sessions]).delete()

        return Response({"deleted": len(owned_sessions), "ids": ids}, status=status.HTTP_200_OK)

    @extend_schema(**SESSION_WARNINGS_GET)
    @action(detail=True, methods=["get"], url_path="warnings")
    def get_session_warnings(self, request, pk=None):
        session = self.get_object()

        warning = SessionWarningMessage.objects.filter(session=session).values("messages").first()

        return Response(warning, status=status.HTTP_200_OK)

    @extend_schema(**SESSION_OUTPUT_FILES_GET)
    @action(detail=True, methods=["get"], url_path="output-files")
    def output_files(self, request, pk=None):
        session = self.get_object()
        outputs = list(
            SessionStorageFile.objects.filter(session=session)
            .select_related("storage_file")
            .order_by("added_at")
        )
        viewable_file_ids = self.get_entity_permission_resolver()._viewable_ids(
            kind_for("file"), [output.storage_file_id for output in outputs]
        )
        return Response(
            SessionOutputFileSerializer(
                outputs, many=True, context={"viewable_file_ids": viewable_file_ids}
            ).data
        )


class RunSession(APIView):
    uses_organization_context = False

    @extend_schema(**RUN_SESSION_POST)
    @not_a_user_change
    def post(self, request):
        request_received_ts = time.time()
        logger.info("Received POST request to start a new session.")

        total_size = sum(f.size for f in request.FILES.values())
        max_mb = round(settings.MAX_TOTAL_FILE_SIZE / 1024 / 1024, 2)
        got_mb = round(total_size / 1024 / 1024, 2)

        if got_mb > max_mb:
            return Response(
                {"files": [f"Total files size exceeds {max_mb:.2f} MB (got {got_mb:.2f} MB)"]},
                status=400,
            )

        serializer = RunSessionSerializer(data=request.data)
        if not serializer.is_valid():
            logger.warning(f"Invalid data received in request: {serializer.errors}")
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        callback_url = serializer.validated_data.get("callback_url")
        callback_secret = serializer.validated_data.get("callback_secret")
        if callback_url is not None and not (
            isinstance(request.auth, ApiKey) and request.auth.key_type == ApiKey.KeyType.SYSTEM
        ):
            raise PermissionDenied("Session callbacks require the system API key.")

        files_dict = {}
        graph_id = serializer.validated_data.get("graph_id")
        graph_uuid = serializer.validated_data.get("graph_uuid")

        graph = get_runnable_graph(
            request.user,
            graph_id=graph_id,
            graph_uuid=graph_uuid,
            api_key_org_id=user_api_key_org_id(request),
        )
        graph_id = graph.id

        parent_session_id = serializer.validated_data.get("parent_session_id")
        if parent_session_id is not None:
            assert_parent_session_in_org(parent_session_id, org_id=graph.org_id)

        variables = serializer.validated_data.get("variables", {})
        for key, file in request.FILES.items():
            files_dict[key] = self._get_file_data(file, file.content_type)

        if files_dict:
            variables["files"] = files_dict
            logger.info(f"Added {len(files_dict)} files to variables.")

        # A sub-flow launched by the subflow_tool is triggered by its parent
        # session, not by a human hitting this endpoint.
        trigger = (
            TriggerSpec.parent_flow(parent_session_id)
            if parent_session_id is not None
            else TriggerSpec.manual()
        )
        api_key = request.auth if isinstance(request.auth, ApiKey) else None
        # Running needs Run on the flow, but a payload value at a declared org path
        # is written back to the flow's shared memory: overriding one is managing
        # the flow's persistent variables, which takes Edit on that flow. A sub-flow
        # payload is built by the parent's agent from whoever started the chain,
        # so the tool key's permissions say nothing about who chose the values.
        allow_persistent_override = parent_session_id is None and (
            EntityPermissionResolver.for_user(request.user, graph.org_id).can(
                kind_for("flow"), graph, Permission.UPDATE
            )
        )
        try:
            # Publish session to: crew, maanger
            session_id = session_manager_service.run_session(
                graph_id=graph_id,
                variables=variables,
                user=request.user,
                api_key=api_key,
                trigger=trigger,
                parent_session_id=parent_session_id,
                token_budget=serializer.validated_data.get("token_budget"),
                callback_url=callback_url,
                callback_secret=callback_secret,
                allow_persistent_override=allow_persistent_override,
            )
            logger.info(f"Session {session_id} successfully started.")
            # session_id exists only now, so the line is written late with the real arrival time.
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="request_received",
                session_id=session_id,
                arrival_ts=request_received_ts,
            )
        except RunAdmissionRefusedError:
            # A refusal is the caller's answer (409), not a failure to start.
            raise
        except APIException as error:
            # The run path raises its domain errors as APIExceptions. Any 4xx one (such as a
            # flow without an entry point, an undeclared secret or a deleted LLM provider)
            # keeps the existing 400 with its message in `error`. A 5xx one, like any other
            # exception, goes to the global handler, which answers without the internal text
            # (503 for an exhausted database pool).
            if status.is_server_error(error.status_code):
                raise
            logger.warning("Session for graph_id {} not started: {}", graph_id, error)
            return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": str(error)})

        return Response(
            data={"session_id": session_id},
            status=status.HTTP_201_CREATED,
        )

    def _get_file_data(self, file, content_type):
        file_bytes = file.read()

        return {
            "name": file.name,
            "base64_data": base64.b64encode(file_bytes).decode("utf-8"),
            "content_type": content_type,
        }


class SessionTestRunView(OrgScopedServiceViewSetMixin, APIView):
    """Test-run a flow from one of its trigger nodes with a designer-written payload."""

    _NODE_ORG_PATH = "graph__org_id"

    @extend_schema(**RUN_SESSION_TEST_POST)
    @not_a_user_change
    def post(self, request):
        # A test run starts a session, so it needs FLOWS.USE; it also executes the
        # node's stored code with a payload the caller wrote, a contributor-level
        # action gated on FLOWS.UPDATE like RunPythonCodeAPIView. Each bit is
        # asserted on its own because a permission check passes on any one bit.
        # Both gates run before body validation and the node lookup, so a caller
        # lacking either always gets the same 403 — whatever the body and whether
        # or not the node exists — and never costs the payload size check.
        org_id = self.get_active_org_id()
        for required_action in (Permission.UPDATE, Permission.USE):
            assert_org_permission(
                user=request.user,
                org_id=org_id,
                resource_type=ResourceType.FLOWS,
                action=required_action,
            )
        serializer = SessionTestRunSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated_data = serializer.validated_data
        strategy = TEST_RUN_STRATEGIES[validated_data["node_type"]]
        # The same two actions on the flow itself; a flow the caller cannot view is
        # answered like a node that does not exist.
        EntityPermissionResolver.for_request(request).assert_can(
            kind_for("flow"),
            [validated_data["graph_id"]],
            Permission.UPDATE | Permission.USE,
            not_found=NotFound(),
        )

        node = self.get_in_active_org_or_404(
            strategy.node_model,
            validated_data["node_id"],
            org_path=self._NODE_ORG_PATH,
            graph_id=validated_data["graph_id"],
        )

        session_id = session_test_run_service.run(
            strategy=strategy,
            node=node,
            payload=validated_data["payload"],
            user=request.user,
            api_key=request.auth if isinstance(request.auth, ApiKey) else None,
        )
        return Response(data={"session_id": session_id}, status=status.HTTP_201_CREATED)


class GetUpdates(APIView):
    uses_organization_context = False

    @extend_schema(**GET_UPDATES_GET)
    def get(self, request, *args, **kwargs):
        session = get_accessible_session(
            request.user, kwargs["session_id"], api_key_org_id=user_api_key_org_id(request)
        )

        return Response(
            data={"status": session.status},
            status=status.HTTP_200_OK,
        )


class StopSession(APIView):
    uses_organization_context = False

    @extend_schema(**STOP_SESSION_POST)
    @not_a_user_change
    def post(self, request, *args, **kwargs):
        session = get_accessible_session(
            request.user,
            kwargs["session_id"],
            Permission.USE,
            api_key_org_id=user_api_key_org_id(request),
        )
        session_manager_service.stop_running_session(session=session)
        return Response(status=status.HTTP_204_NO_CONTENT)


class NotifyEmailView(APIView):
    """sends a notification email via notification_tool
    (channel='email'). Reuses NotificationEmailSender (Django's send_mail /
    EMAIL_BACKEND -- the same transport PasswordResetEmailSender uses), NOT a
    parallel SMTP client. Requires auth (same DEFAULT_PERMISSION_CLASSES /
    DEFAULT_AUTHENTICATION_CLASSES as every other endpoint), but auth alone
    does not prevent abuse: this is driven by notification_tool (LLM output),
    so a prompt-injected agent or a leaked API key could otherwise send
    unlimited mail to arbitrary external addresses from our domain.
    NotifyEmailThrottle caps that per authenticated user.

    Plugin service accounts are refused: no resource type governs mail, so a
    plugin's declared access could not cap it."""

    permission_classes = [IsAuthenticated, DenyPluginCredential]
    uses_organization_context = False
    # Extends the defaults rather than replacing them, so a default throttle
    # (such as the per-plugin request rate) still applies here.
    throttle_classes = [*api_settings.DEFAULT_THROTTLE_CLASSES, NotifyEmailThrottle]

    @extend_schema(
        summary="Send a notification email",
        request=NotifyEmailSerializer,
    )
    @not_a_user_change
    def post(self, request, *args, **kwargs):
        serializer = NotifyEmailSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        to_email = serializer.validated_data["to"]
        subject = serializer.validated_data["subject"]
        message = serializer.validated_data["message"]

        sent, error = notification_email_sender.send(to=to_email, subject=subject, message=message)
        if not sent:
            return Response(
                {"message": f"Failed to send notification email: {error}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return Response({"sent": True}, status=status.HTTP_200_OK)


class RunPythonCodeAPIView(APIView):
    _org_context = OrgContextService()

    @extend_schema(**RUN_PYTHON_CODE_POST)
    @not_a_user_change
    def post(self, request):
        serializer = RunPythonCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        variables = serializer.validated_data["variables"]

        # Executing stored code is a contributor-level action, gated on
        # FLOWS.UPDATE; code a trigger node owns also needs FLOWS.USE, as testing
        # the trigger itself does, whichever way the request names the code. The
        # code must also be visible to the active org, so a caller cannot run
        # another org's code by passing its id (rejected like a non-existent pk —
        # existence never leaks).
        org_id = self._org_context.resolve(request=request, view_kwargs=getattr(self, "kwargs", {}))
        self._assert_flows_permission(request.user, org_id, Permission.UPDATE)
        target = serializer.validated_data.get("target")
        if target is not None:
            code_run_target = CODE_RUN_TARGETS[target["type"]]
            # The slot type alone says whether a trigger owns the code, so this gate
            # runs before the lookup and a 403 says nothing about the target.
            required = Permission.UPDATE
            if code_run_target.owner_is_trigger_node:
                self._assert_flows_permission(request.user, org_id, Permission.USE)
                required |= Permission.USE
            # The same actions on the flow that owns the slot; a slot of a flow the
            # caller cannot view is answered like one that does not exist.
            self._assert_on_flows(
                request.user,
                org_id,
                code_run_target.model.objects.filter(
                    pk=target["id"], graph__org_id=org_id
                ).values_list("graph_id", flat=True),
                required,
                not_found=ValidationError(
                    {"target": [f'Invalid pk "{target["id"]}" - object does not exist.']}
                ),
            )
            try:
                execution_id = run_python_code_service.run_target(
                    target_type=target["type"],
                    target_id=target["id"],
                    variables=variables,
                    organization_id=org_id,
                    user=request.user,
                )
            except CodeRunTargetNotFoundError as error:
                raise ValidationError(
                    {"target": [f'Invalid pk "{error.target_id}" - object does not exist.']}
                ) from error
            return Response({"execution_id": execution_id}, status=status.HTTP_200_OK)

        python_code = serializer.validated_data["python_code"]
        not_found = ValidationError(
            {"python_code_id": [f'Invalid pk "{python_code.pk}" - object does not exist.']}
        )
        if not PythonCode.objects.filter(
            self._python_code_visible_q(org_id), pk=python_code.pk
        ).exists():
            raise not_found
        # A tool's code runs with the tool's secrets: it needs Edit on the tool, and the
        # code of a tool the caller cannot view is answered like code that does not exist.
        # The base manager names a tool in the recycle bin too, so its code is answered
        # as missing instead of running with no tool to check.
        resolver = EntityPermissionResolver.for_user(request.user, org_id)
        resolver.assert_can(
            kind_for("python_tool"),
            PythonCodeTool._base_manager.filter(python_code_id=python_code.pk).values_list(
                "pk", flat=True
            ),
            Permission.UPDATE,
            not_found=not_found,
        )
        # Code a node holds needs Edit on that node's flow, and code a trigger node holds
        # also Run, asked in one check; code of a flow the caller cannot view is answered
        # like code that does not exist, before anything about Run. A tool's code has no
        # flow. Run held on the flow implies it on the type, so no type gate is asked.
        required = Permission.UPDATE
        if trigger_node_owns_python_code(python_code.pk, org_id):
            required |= Permission.USE
        resolver.assert_can(
            kind_for("flow"),
            _flow_ids_holding_python_code(python_code.pk),
            required,
            not_found=not_found,
        )

        execution_id = run_python_code_service.run_code(
            python_code_id=python_code.id,
            varaibles=variables,
            organization_id=org_id,
            user=request.user,
        )
        return Response({"execution_id": execution_id}, status=status.HTTP_200_OK)

    @staticmethod
    def _assert_flows_permission(user, org_id: int, action: Permission) -> None:
        assert_org_permission(
            user=user, org_id=org_id, resource_type=ResourceType.FLOWS, action=action
        )

    @staticmethod
    def _assert_on_flows(
        user, org_id: int, flow_ids, action: Permission, *, not_found: APIException
    ) -> None:
        EntityPermissionResolver.for_user(user, org_id).assert_can(
            kind_for("flow"), flow_ids, action, not_found=not_found
        )

    @staticmethod
    def _python_code_visible_q(org_id: int) -> Q:
        """A PythonCode is visible to an org if it is referenced by an org-owned
        tool (built-in tools are global) or by a node in one of the org's
        graphs. Used to scope run-python-code so a caller cannot execute another
        org's stored code by id."""
        visible = Q(pythoncodetool__built_in=True) | Q(pythoncodetool__org_id=org_id)
        for flow_path in _PYTHON_CODE_HOLDER_FLOW_PATHS:
            visible |= Q(**{f"{flow_path}__org_id": org_id})
        return visible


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
            return Response(
                data={"error": str(serializer.errors)},
                status=status.HTTP_400_BAD_REQUEST,
            )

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

        # Outside the try below, whose generic handler would turn the 409 into a 400.
        assert_run_admitted(RunSubject(RunKind.REALTIME, agent_definition_id, org_id))

        try:
            connection_key = realtime_service.init_realtime_agent_definition(
                agent_definition_id=agent_definition_id,
                config=config,
                user_id=user_id,
                org_id=org_id,
            )
        except Exception as e:
            logger.exception(
                f"Error occurred while creating realtime agent for agent_definition_id {agent_definition_id}"
            )
            return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": str(e)})
        else:
            return Response(data={"connection_key": connection_key}, status=status.HTTP_201_CREATED)

    @staticmethod
    def _no_such_agent_definition(agent_definition_id: int) -> ValidationError:
        return ValidationError(
            {"agent_definition_id": f'Invalid pk "{agent_definition_id}" - object does not exist.'}
        )


class QuickstartView(APIView):
    """
    API endpoint for managing quickstart configurations.

    Reading the status requires LLM config read permission in the active organization
    (it renders the last quickstart LLM and embedding configs); running a quickstart
    requires LLM config create permission. Each handler asserts its own action: a plain
    APIView has no DRF action for HasOrgPermission to map.
    """

    permission_classes = [IsAuthenticated]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    _org_context = OrgContextService()

    @extend_schema(**QUICKSTART_GET)
    def get(self, request):
        org_id = self._org_context.resolve(request=request, view_kwargs=getattr(self, "kwargs", {}))
        # Outside the try below: its broad except would turn the 403 into a 500.
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=self.rbac_resource_type,
            action=Permission.READ,
        )
        try:
            supported_providers = list(quickstart_service.get_supported_providers())
            last_config = quickstart_service.get_last_quickstart(org_id)
            is_synced = (
                quickstart_service.is_synced(last_config, org_id=org_id) if last_config else False
            )

            data = QuickstartStatusSerializer(
                {
                    "supported_providers": supported_providers,
                    "last_config": last_config,
                    "is_synced": is_synced,
                },
                context={"request": request},
            ).data
            return Response(data, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f"Error getting quickstart status: {e!s}")
            return Response(
                data={"detail": "Failed to retrieve quickstart status"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @extend_schema(**QUICKSTART_POST)
    def post(self, request):
        # The request must be in context: OrgScopedPrimaryKeyRelatedField reads the
        # active org from it and denies every pk without it (fail-safe).
        serializer = QuickstartSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)

        provider = serializer.validated_data["provider"]
        api_key = serializer.validated_data.get("api_key")
        secret = serializer.validated_data.get("api_key_secret_id")
        org_id = resolve_active_org_id(request)
        assert_org_permission(
            user=request.user,
            org_id=org_id,
            resource_type=self.rbac_resource_type,
            action=Permission.CREATE,
        )
        # After the CREATE gate, so a caller who may not create configs at all gets
        # its 403 rather than a secret Use 400.
        check_quickstart(actor_from_request(request), serializer.validated_data)

        result = quickstart_service.quickstart(
            provider=provider,
            api_key=api_key,
            secret=secret,
            org_id=org_id,
            user=request.user,
        )

        if not result.get("success", False):
            # A curated refusal is the caller's to fix (400); anything else is a
            # server failure, and its message is already the generic one.
            return Response(
                data={"detail": "Error quickstart", "error": result.get("error")},
                status=(
                    status.HTTP_500_INTERNAL_SERVER_ERROR
                    if result.get("unexpected", False)
                    else status.HTTP_400_BAD_REQUEST
                ),
            )

        config_name = result["config_name"]
        configs = QuickstartConfigSerializer(
            {
                "config_name": config_name,
                "llm_config": result["llm_config"],
                "embedding_config": result["embedding_config"],
            },
            context={"request": request},
        ).data
        return Response(
            data={
                "detail": "Quickstart initiated successfully!",
                "config_name": config_name,
                "configs": configs,
            },
            status=status.HTTP_200_OK,
        )


class QuickstartApplyView(APIView):
    """
    Applies a quickstart config to DefaultModels.
    If config_name is omitted, the most recently created quickstart config is used.

    Writes the active organization's DefaultModels row and requires LLM config create and
    update permissions.
    """

    permission_classes = [IsAuthenticated]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    # Checked one by one: a combined IntFlag passes `can()` when either bit is held.
    rbac_required_actions = (Permission.CREATE, Permission.UPDATE)

    @extend_schema(**QUICKSTART_APPLY_POST)
    def post(self, request):
        org_id = resolve_active_org_id(request)
        for required_action in self.rbac_required_actions:
            assert_org_permission(
                user=request.user,
                org_id=org_id,
                resource_type=self.rbac_resource_type,
                action=required_action,
            )
        last = quickstart_service.get_last_quickstart(org_id)
        if not last:
            return Response(
                {"detail": "No quickstart config found. Run POST /quickstart/ first."},
                status=status.HTTP_404_NOT_FOUND,
            )

        dm = quickstart_service.apply_to_default_models(last["config_name"], org_id=org_id)
        return Response(
            DefaultModelsSerializer(dm, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class RagOrgLookupMixin:
    """The RAG models by `rag_type` and the path to their owning org, for org-scoped lookups."""

    _RAG_MODELS = {"naive": NaiveRag, "graph": GraphRag}
    _RAG_ORG_PATH = "base_rag_type__source_collection__org_id"


class ProcessRagIndexingView(RagOrgLookupMixin, OrgScopedServiceViewSetMixin, APIView):
    """
    View for triggering RAG indexing (chunking + embedding).
    All business logic is handled by IndexingService.
    """

    @extend_schema(**PROCESS_RAG_INDEXING_POST)
    def post(self, request):
        serializer = ProcessRagIndexingSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        rag_id = serializer.validated_data["rag_id"]
        rag_type = serializer.validated_data["rag_type"]
        document_config_ids = serializer.validated_data["document_config_ids"]

        org_id = self.get_active_org_id()
        model = self._RAG_MODELS.get(rag_type)
        if model is None:
            return Response(
                {"error": f"Unknown rag_type '{rag_type}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        rag = self.get_in_active_org_or_404(
            model, rag_id, self._RAG_ORG_PATH, entity_action=Permission.UPDATE
        )

        indexing_data = IndexingService.validate_and_prepare_indexing(rag_id, rag_type, org_id)
        principal = pinned_principal_of_user(request.user)
        marker_fields = (
            "embedder_extra_headers",
            "llm_extra_headers",
            "embedder_connection",
            "llm_connection",
        )
        if principal is not None:
            # The header and connection markers resolve below by name, as a run's do when
            # it starts.
            assert_may_resolve_markers(
                principal=principal,
                names=set().union(
                    *(extract_secret_marker_names(indexing_data[field]) for field in marker_fields)
                ),
            )
        secret_resolver = SecretResolver()

        embedding_api_key_secret_id = indexing_data["embedder_api_key_secret_id"]
        embedding_api_key = secret_resolver.resolve_sealed(
            secret_id=embedding_api_key_secret_id,
            org_id=org_id,
        )

        llm_api_key_secret_id = indexing_data.get("llm_api_key_secret_id")
        if llm_api_key_secret_id is not None:
            llm_api_key = secret_resolver.resolve_sealed(
                secret_id=llm_api_key_secret_id,
                org_id=org_id,
            )
        else:
            llm_api_key = None

        embedding_extra_headers = secret_resolver.resolve_header_markers(
            headers=indexing_data["embedder_extra_headers"],
            org_id=org_id,
            context="EmbeddingConfig.extra_headers",
        )
        llm_extra_headers = secret_resolver.resolve_header_markers(
            headers=indexing_data["llm_extra_headers"],
            org_id=org_id,
            context="LLMConfig.extra_headers",
        )
        embedding_connection = secret_resolver.resolve_header_markers(
            headers=indexing_data["embedder_connection"],
            org_id=org_id,
            context="EmbeddingConfig.connection",
        )
        llm_connection = secret_resolver.resolve_header_markers(
            headers=indexing_data["llm_connection"],
            org_id=org_id,
            context="LLMConfig.connection",
        )

        with KnowledgeClient() as client:
            client.index(
                strategy=RAGStrategy(rag_type),
                rag_id=rag_id,
                document_ids=frozenset(document_config_ids),
                embedding_api_key=embedding_api_key,
                llm_api_key=llm_api_key,
                embedding_extra_headers=embedding_extra_headers,
                llm_extra_headers=llm_extra_headers,
                embedding_connection=embedding_connection,
                llm_connection=llm_connection,
                embedding_parameters=indexing_data["embedder_parameters"],
                llm_parameters=indexing_data["llm_parameters"],
            )
        record_rag_change(rag.base_rag_type.source_collection, changed=True)

        return Response(
            {
                "detail": "Indexing process accepted",
                "rag_id": rag_id,
                "rag_type": rag_type,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class ProcessRagIndexingEstimateView(RagOrgLookupMixin, OrgScopedServiceViewSetMixin, APIView):
    """Read-only token and cost estimate for an indexing run, computed by knowledge_new.

    Takes the same body and needs the same permission as `ProcessRagIndexingView`, so
    the estimate is available to exactly the users who can start the indexing. A naive
    body may add `document_configs`: chunking settings the user has not saved yet, which
    are merged into the stored configs and validated, but never persisted.
    """

    # Chunking whole documents in memory is slower than the indexing hand-off call.
    _KNOWLEDGE_TIMEOUT_SECONDS = 60.0

    @extend_schema(
        request=ProcessRagIndexingEstimateSerializer, responses={200: OpenApiTypes.OBJECT}
    )
    @reads_only
    def post(self, request):
        serializer = ProcessRagIndexingEstimateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        rag_id = serializer.validated_data["rag_id"]
        rag_type = serializer.validated_data["rag_type"]
        document_config_ids = serializer.validated_data["document_config_ids"]
        document_configs = serializer.validated_data["document_configs"]

        model = self._RAG_MODELS[rag_type]
        # Enforces org scoping before the GraphRAG 400, so another org's RAG returns 404.
        self.get_in_active_org_or_404(
            model, rag_id, self._RAG_ORG_PATH, entity_action=Permission.UPDATE
        )

        if rag_type == "graph":
            return Response(
                {"error": "Estimate is not available for GraphRAG."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            chunking_overrides = NaiveRagService.resolve_effective_document_configs(
                rag_id, document_configs
            )
        except DocumentConfigNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except InvalidChunkParametersException as e:
            return Response(
                {"error": e.errors[0]["reason"], "errors": e.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with KnowledgeClient(timeout=self._KNOWLEDGE_TIMEOUT_SECONDS) as client:
            estimate = client.index_estimate(
                strategy=RAGStrategy(rag_type),
                rag_id=rag_id,
                document_ids=frozenset(document_config_ids),
                chunking_overrides=chunking_overrides,
            )

        return Response(estimate, status=status.HTTP_200_OK)


class CancelRagIndexingView(OrgScopedServiceViewSetMixin, APIView):
    _RAG_MODELS: ClassVar[dict] = {"naive": NaiveRag, "graph": GraphRag}
    _RAG_ORG_PATH = "base_rag_type__source_collection__org_id"

    @extend_schema(**CANCEL_RAG_INDEXING_DELETE)
    def delete(self, request, rag_type: str, rag_id: int):
        model = self._RAG_MODELS.get(rag_type)
        if model is None:
            return Response(
                {"error": f"Unknown rag_type '{rag_type}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        rag = self.get_in_active_org_or_404(
            model, rag_id, self._RAG_ORG_PATH, entity_action=Permission.UPDATE
        )
        cancelled = True
        try:
            with KnowledgeClient() as client:
                client.cancel(strategy=RAGStrategy(rag_type), rag_id=rag_id, operation="index")
        except ClientResourceNotFoundError:
            cancelled = False  # No indexing was running.
        record_rag_change(rag.base_rag_type.source_collection, changed=cancelled)
        return Response(status=status.HTTP_204_NO_CONTENT)


# class ProcessCollectionEmbeddingView(APIView):
#     @extend_schema(request=ProcessCollectionEmbeddingSerializer)
#     def post(self, request):
#         serializer = ProcessCollectionEmbeddingSerializer(data=request.data)
#         if serializer.is_valid():
#             collection_id = serializer["collection_id"].value
#             if not SourceCollection.objects.filter(
#                 collection_id=collection_id
#             ).exists():
#                 return Response(status=status.HTTP_404_NOT_FOUND)
#             redis_service.publish_source_collection(collection_id=collection_id)
#             return Response(status=status.HTTP_202_ACCEPTED)


class TelegramTriggerNodeAvailableFieldsView(APIView):
    """
    GET endpoint that returns all possible fields that can be created
    for TelegramTriggerNode.
    """

    uses_organization_context = False

    @extend_schema(**TELEGRAM_TRIGGER_AVAILABLE_FIELDS_GET)
    def get(self, request, format=None):
        data = load_telegram_trigger_fields()
        serializer = TelegramTriggerNodeDataFieldsSerializer({"data": data})
        return Response(serializer.data, status=status.HTTP_200_OK)


class PythonNodeLastTestInputView(OrgScopedServiceViewSetMixin, APIView):
    """
    GET last tests input for python node from last
    successfull session with that node
    """

    _PYTHONNODE_ORG_PATH = "graph__org_id"

    @extend_schema(**_LAST_TEST_INPUT_SWAGGER)
    def get(self, request, pk):
        # A node of a flow the caller cannot view is not found, like a missing one.
        python_node = self.get_in_active_org_or_404(
            PythonNode, pk, org_path=self._PYTHONNODE_ORG_PATH, entity_action=Permission.READ
        )

        python_node_name = runtime_node_name(
            node_name=python_node.node_name,
            node_number=python_node.node_number,
            node_id=python_node.pk,
        )
        found_input = (
            GraphSessionMessage.objects.filter(
                session__graph_id=python_node.graph_id,
                session__status=Session.SessionStatus.END,
                name=python_node_name,
                message_data__message_type="start",
            )
            .order_by("-session__created_at", "-created_at")
            .values_list("message_data__input", flat=True)
            .first()
        )

        if found_input is None:
            return Response(
                {
                    "detail": "No matching test input found for this node.",
                    "input": None,
                },
                status=status.HTTP_200_OK,
            )

        return Response(
            {
                "detail": "Last test input retrieved successfully.",
                "input": found_input,
            },
            status=status.HTTP_200_OK,
        )
