from rest_framework import serializers
from tables.models import ApprovalRequest

DECISION_COMMENT_MAX_LENGTH = 2000


class CrewEnvelopeSerializer(serializers.Serializer):
    tokens_used = serializers.IntegerField(min_value=0)
    remembered_outputs = serializers.ListField(
        child=serializers.CharField(allow_blank=True, trim_whitespace=False), default=list
    )


class SessionPauseSerializer(serializers.Serializer):
    """The body crew POSTs when a session reaches a Human approval node (`PauseRequest`).

    Only documents the request in the schema: the view validates it with `PauseRequest`.
    """

    interrupt_id = serializers.CharField(max_length=255)
    node_id = serializers.IntegerField()
    message = serializers.CharField(allow_blank=True, trim_whitespace=False)
    checkpoint = serializers.CharField(help_text="Base64 of the LangGraph checkpoint.")
    checkpoint_format = serializers.CharField(max_length=64)
    langgraph_version = serializers.CharField(max_length=64)
    envelope = CrewEnvelopeSerializer()


class ApproverCandidateSerializer(serializers.Serializer):
    id = serializers.IntegerField(source="user_id")
    name = serializers.CharField()
    email = serializers.CharField(source="user__email")


class ApproverCandidatesQuerySerializer(serializers.Serializer):
    search = serializers.CharField(required=False, allow_blank=True, default="")


class ApprovalRequestListQuerySerializer(serializers.Serializer):
    PENDING = "pending"
    DECIDED = "decided"

    status = serializers.ChoiceField(choices=[PENDING, DECIDED], default=PENDING)


class ApprovalFlowSerializer(serializers.Serializer):
    id = serializers.IntegerField(source="flow_id")
    name = serializers.CharField(source="flow_name")


class ApprovalRequestSerializer(serializers.ModelSerializer):
    """A request as its approver sees it in the Approvals list.

    Needs requests from `ApprovalRequest.objects.with_flow()`, and `can_open_session` in
    the context: whether the caller has FLOWS:READ in the org.
    """

    flow = ApprovalFlowSerializer(source="*")
    decided_by_display = serializers.SerializerMethodField()
    can_open_session = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalRequest
        fields = [
            "id",
            "status",
            "message",
            "flow",
            "session_id",
            "created_at",
            "expires_at",
            "decided_at",
            "decided_by_display",
            "decision_comment",
            "can_open_session",
        ]
        read_only_fields = fields

    def get_decided_by_display(self, request: ApprovalRequest) -> str | None:
        return (request.decision or {}).get("decided_by_display")

    def get_can_open_session(self, request: ApprovalRequest) -> bool:
        return self.context["can_open_session"]


class ApprovalDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(
        choices=[ApprovalRequest.Status.APPROVED.value, ApprovalRequest.Status.REJECTED.value]
    )
    comment = serializers.CharField(
        max_length=DECISION_COMMENT_MAX_LENGTH,
        required=False,
        allow_null=True,
        allow_blank=True,
        default=None,
    )


class StopWaitingSessionsSerializer(serializers.Serializer):
    """The caller agrees that the flow change stops the flow's sessions waiting for approval."""

    stop_waiting_sessions = serializers.BooleanField(default=False)
