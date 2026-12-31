"""Human approval endpoints for people: approver candidates (flow editors), the Approvals
list and the in-app decision (listed member approvers).

Approvers need no flow permission (FLOWS:USE would also let them run the flow), so the
list and the decision have no verb gate: the row scope is the gate. A request is visible
only in its session's org and only to a member it lists; anything else is a 404.
"""

from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    PolymorphicProxySerializer,
    extend_schema,
)
from rbac.access.asserts import assert_org_permission
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import DenyPluginCredential, IsPerson
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedServiceViewSetMixin
from rest_framework import generics
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from tables.models import ApprovalRequest, Graph
from tables.models.user import User
from tables.serializers.approval_serializers import (
    ApprovalDecisionSerializer,
    ApprovalRequestListQuerySerializer,
    ApprovalRequestSerializer,
    ApproverCandidateSerializer,
    ApproverCandidatesQuerySerializer,
    OneChoiceAnswerSerializer,
    SeveralChoicesAnswerSerializer,
    TextAnswerSerializer,
    decision_serializer_for,
)
from tables.services.approvals.approval_list_query import ApprovalListQuery
from tables.services.approvals.approver_directory import OrgApproverDirectory
from tables.services.approvals.decision_service import ApprovalDecisionService
from user_audit.read_only import reads_only
from utils.pagination import DefaultLimitOffsetPagination


class ApproverCandidatesView(OrgScopedServiceViewSetMixin, APIView):
    """List the members a flow editor may pick as approvers.

    Needs Edit and Run on the flow and MEMBERSHIPS:READ in the active org.
    """

    # The member directory is for a person filling the picker: never a plugin or the system key.
    permission_classes = [IsAuthenticated, DenyPluginCredential, IsPerson]

    @extend_schema(
        parameters=[ApproverCandidatesQuerySerializer],
        description="Needs UPDATE and USE on flows and READ on memberships in the active org.",
        responses={
            200: ApproverCandidateSerializer(many=True),
            403: OpenApiResponse(
                description="Missing UPDATE or USE on flows, or READ on memberships."
            ),
        },
    )
    @reads_only
    def get(self, request, graph_id: int):
        org_id = self.get_active_org_id()
        # Only a caller who may change approvers (edit and run the flow, see the members)
        # may list candidates.
        assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.UPDATE)
        assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.USE)
        assert_org_permission(request.user, org_id, ResourceType.MEMBERSHIPS, Permission.READ)
        # Edit and Run on this very flow: a flow the caller cannot view is a 404.
        graph = self.get_in_active_org_or_404(Graph, graph_id, entity_action=Permission.UPDATE)
        EntityPermissionResolver.for_request(request).assert_can(
            kind_for("flow"), [graph.pk], Permission.USE, not_found=NotFound()
        )
        query = ApproverCandidatesQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        candidates = OrgApproverDirectory(org_id).candidates(query.validated_data["search"])
        return Response(ApproverCandidateSerializer(candidates, many=True).data)


class ApprovalRequestScopeMixin(OrgScopedServiceViewSetMixin):
    """The approval requests of the active org that list the caller as a member approver."""

    def listed_requests(self):
        if not isinstance(self.request.user, User):
            # A pinned principal (plugin credential) is never a listed approver.
            return ApprovalRequest.objects.none()
        return ApprovalRequest.objects.listing_member(
            org_id=self.get_active_org_id(), user_id=self.request.user.pk
        )

    def get_serializer_context(self):
        return {
            **super().get_serializer_context(),
            "can_open_session": PermissionResolver()
            .resolve(user=self.request.user, org_id=self.get_active_org_id())
            .can(ResourceType.FLOWS, Permission.READ),
        }


class ApprovalRequestPagination(DefaultLimitOffsetPagination):
    """Pages of the Approvals list; the view adds `tab_counts` and `flow_counts` to the body."""

    default_limit = 20
    max_limit = 200

    def get_paginated_response_schema(self, schema):
        paginated = super().get_paginated_response_schema(schema)
        paginated["properties"]["tab_counts"] = {
            "type": "object",
            "description": "Totals of both tabs under `search` and `response_type` "
            "(not `decided_status`).",
            "properties": {"pending": {"type": "integer"}, "decided": {"type": "integer"}},
            "required": ["pending", "decided"],
        }
        paginated["properties"]["flow_counts"] = {
            "type": "object",
            "description": "For each flow on this page, keyed by flow id: its rows under "
            "every filter, on all pages.",
            "additionalProperties": {"type": "integer"},
        }
        paginated["required"] = [*paginated["required"], "tab_counts", "flow_counts"]
        return paginated


class ApprovalRequestListView(ApprovalRequestScopeMixin, generics.ListAPIView):
    serializer_class = ApprovalRequestSerializer
    pagination_class = ApprovalRequestPagination
    # Only tells the schema the model; `list` builds the rows from `listed_requests()`.
    queryset = ApprovalRequest.objects.none()

    @extend_schema(
        parameters=[ApprovalRequestListQuerySerializer],
        description="The caller's requests in the active org, one tab at a time. "
        "`limit` defaults to 20; a larger one than 200 is cut to 200.",
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def list(self, request, *args, **kwargs):
        query = ApprovalRequestListQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        approval_list = ApprovalListQuery(self.listed_requests(), **query.validated_data)
        page = self.paginate_queryset(approval_list.rows())
        response = self.get_paginated_response(self.get_serializer(page, many=True).data)
        response.data["tab_counts"] = approval_list.tab_counts()
        response.data["flow_counts"] = approval_list.flow_counts(
            approval.flow_id for approval in page
        )
        return response


class ApprovalRequestDecideView(ApprovalRequestScopeMixin, generics.GenericAPIView):
    serializer_class = ApprovalDecisionSerializer

    @extend_schema(
        request=PolymorphicProxySerializer(
            component_name="ApprovalDecide",
            serializers=[
                ApprovalDecisionSerializer,
                OneChoiceAnswerSerializer,
                SeveralChoicesAnswerSerializer,
                TextAnswerSerializer,
            ],
            resource_type_field_name=None,
        ),
        responses={
            200: ApprovalRequestSerializer,
            400: OpenApiResponse(
                description="The body does not fit the form the request was opened with: "
                "Boolean takes `decision` and `comment`, Choices and Text take `answer`. "
                'A Choices request that offers "Other" takes `other_answer` instead of '
                "`answer`, never both."
            ),
            404: OpenApiResponse(
                description="Unknown request, another org, or not a listed approver."
            ),
            409: OpenApiResponse(
                description="`already_decided`; `context` holds `status` and `decided_by_display`."
            ),
        },
        parameters=[OpenApiParameter("request_id", int, OpenApiParameter.PATH)],
    )
    def post(self, request, request_id: int):
        if not isinstance(request.user, User):
            # A pinned principal (plugin credential) is never a listed approver.
            raise NotFound()
        approval = (
            self.listed_requests()
            .only("pk", "response_type", "choices", "allow_multiple_choices", "allow_other_answer")
            .filter(pk=request_id)
            .first()
        )
        if approval is None:
            raise NotFound()
        body = decision_serializer_for(approval, request.data)
        body.is_valid(raise_exception=True)
        decided = ApprovalDecisionService().decide(
            request_id=request_id,
            org_id=self.get_active_org_id(),
            user=request.user,
            decision=body.validated_data.get("decision"),
            answer=body.validated_data.get("answer"),
            other_answer=body.validated_data.get("other_answer"),
            comment=body.validated_data.get("comment"),
        )
        return Response(
            ApprovalRequestSerializer(decided, context=self.get_serializer_context()).data
        )
