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
from tables.services.approvals.approver_directory import OrgApproverDirectory
from tables.services.approvals.decision_service import ApprovalDecisionService
from user_audit.read_only import reads_only


class ApproverCandidatesView(OrgScopedServiceViewSetMixin, APIView):
    """Members a flow editor with FLOWS:UPDATE and FLOWS:USE can list as approvers."""

    # The member directory is for a person filling the picker: never a plugin or the system key.
    permission_classes = [IsAuthenticated, DenyPluginCredential, IsPerson]

    @extend_schema(
        parameters=[ApproverCandidatesQuerySerializer],
        responses={200: ApproverCandidateSerializer(many=True)},
    )
    @reads_only
    def get(self, request, graph_id: int):
        org_id = self.get_active_org_id()
        # Only a caller who may change approvers (edit and run the flow) may list candidates.
        assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.UPDATE)
        assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.USE)
        self.get_in_active_org_or_404(Graph, graph_id)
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


class ApprovalRequestListView(ApprovalRequestScopeMixin, generics.ListAPIView):
    serializer_class = ApprovalRequestSerializer

    @extend_schema(parameters=[ApprovalRequestListQuerySerializer])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        query = ApprovalRequestListQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        requests = self.listed_requests().with_flow()
        if query.validated_data["status"] == ApprovalRequestListQuerySerializer.PENDING:
            requests = requests.filter(status=ApprovalRequest.Status.PENDING)
        else:
            requests = requests.exclude(status=ApprovalRequest.Status.PENDING)
        return requests.order_by("-created_at", "-pk")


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
                "Boolean takes `decision` and `comment`, Choices and Text take `answer`."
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
            .only("pk", "response_type", "choices", "allow_multiple_choices")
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
            comment=body.validated_data.get("comment"),
        )
        return Response(
            ApprovalRequestSerializer(decided, context=self.get_serializer_context()).data
        )
