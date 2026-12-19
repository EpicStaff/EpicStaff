from collections.abc import Sequence

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from src.shared.runtime_node_name import runtime_node_name_to_label
from tables.models import ApprovalRequest, ApprovalResponseType
from tables.services.approvals.approval_list_query import ApprovalListQuery

DECISION_COMMENT_MAX_LENGTH = 2000
APPROVAL_SEARCH_MAX_LENGTH = 200
TEXT_ANSWER_MAX_LENGTH = 5000


class _StrictCharField(serializers.CharField):
    """A CharField that refuses numbers instead of turning them into strings."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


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
    status = serializers.ChoiceField(
        choices=[ApprovalListQuery.PENDING, ApprovalListQuery.DECIDED],
        default=ApprovalListQuery.PENDING,
    )
    search = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=APPROVAL_SEARCH_MAX_LENGTH,
        help_text="Case-insensitive text in the flow name, the node name or the message.",
    )
    response_type = serializers.ChoiceField(choices=ApprovalResponseType.choices, required=False)
    decided_status = serializers.ChoiceField(
        choices=[
            status.value
            for status in ApprovalRequest.Status
            if status != ApprovalRequest.Status.PENDING
        ],
        required=False,
        help_text="Only with `status=decided`; ignored for pending requests.",
    )
    order = serializers.ChoiceField(
        choices=[ApprovalListQuery.OLDEST, ApprovalListQuery.NEWEST],
        required=False,
        help_text="By `created_at` for pending requests (default `oldest`), by "
        "`decided_at` for decided ones (default `newest`).",
    )


class ApprovalFlowSerializer(serializers.Serializer):
    id = serializers.IntegerField(source="flow_id")
    name = serializers.CharField(source="flow_name")


class ApprovalRequestSerializer(serializers.ModelSerializer):
    """A request as its approver sees it in the Approvals list.

    Needs requests from `ApprovalRequest.objects.with_flow()`, and `can_open_session` in
    the context: whether the caller has FLOWS:READ in the org.
    """

    flow = ApprovalFlowSerializer(source="*")
    node_name = serializers.SerializerMethodField()
    decided_by_display = serializers.SerializerMethodField()
    answer = serializers.SerializerMethodField()
    can_open_session = serializers.SerializerMethodField()

    def get_node_name(self, approval: ApprovalRequest) -> str:
        """The node's current name, else its label at the pause (without the id suffix)."""
        return approval.current_node_name or runtime_node_name_to_label(approval.runtime_node_name)

    class Meta:
        model = ApprovalRequest
        fields = [
            "id",
            "status",
            "message",
            "flow",
            "node_name",
            "session_id",
            "created_at",
            "expires_at",
            "decided_at",
            "decided_by_display",
            "decision_comment",
            "response_type",
            "choices",
            "allow_multiple_choices",
            "answer",
            "can_open_session",
        ]
        read_only_fields = fields

    def get_decided_by_display(self, request: ApprovalRequest) -> str | None:
        return (request.decision or {}).get("decided_by_display")

    @extend_schema_field(
        {
            "oneOf": [
                {"type": "boolean"},
                {"type": "string"},
                {"type": "array", "items": {"type": "string"}},
            ],
            "nullable": True,
        }
    )
    def get_answer(self, request: ApprovalRequest) -> bool | str | list[str] | None:
        return (request.decision or {}).get("answer")

    def get_can_open_session(self, request: ApprovalRequest) -> bool:
        return self.context["can_open_session"]


class ApprovalDecisionSerializer(serializers.Serializer):
    """The decision on a Boolean form: approve or reject, with an optional comment."""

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

    def validate(self, attrs):
        if "answer" in self.initial_data:
            raise serializers.ValidationError(
                {"answer": "A Boolean form takes a decision, not an answer."},
                code="not_allowed",
            )
        return attrs


def _not_offered() -> serializers.ValidationError:
    return serializers.ValidationError("Pick one of the options.", code="invalid_choice")


class OneChoiceAnswerSerializer(serializers.Serializer):
    """One option of a Choices form that allows a single answer, stored as a one-item list."""

    answer = _StrictCharField(trim_whitespace=False)

    def __init__(self, *args, options: Sequence[str] = (), **kwargs):
        super().__init__(*args, **kwargs)
        self._options = list(options)

    def validate_answer(self, answer: str) -> list[str]:
        if answer not in self._options:
            raise _not_offered()
        return [answer]


class SeveralChoicesAnswerSerializer(serializers.Serializer):
    """One or more different options of a Choices form, stored in the order of the options."""

    answer = serializers.ListField(child=_StrictCharField(trim_whitespace=False), allow_empty=False)

    def __init__(self, *args, options: Sequence[str] = (), **kwargs):
        super().__init__(*args, **kwargs)
        self._options = list(options)

    def validate_answer(self, answer: list[str]) -> list[str]:
        for option in answer:
            if option not in self._options:
                raise _not_offered()
        if len(set(answer)) < len(answer):
            raise serializers.ValidationError("Pick each option once.", code="duplicate")
        return sorted(answer, key=self._options.index)


class TextAnswerSerializer(serializers.Serializer):
    """The text of a Text form."""

    answer = _StrictCharField(max_length=TEXT_ANSWER_MAX_LENGTH, trim_whitespace=False)

    def validate_answer(self, answer: str) -> str:
        if not answer.strip():
            raise serializers.ValidationError("Write an answer.", code="blank")
        return answer


def decision_serializer_for(approval: ApprovalRequest, data) -> serializers.Serializer:
    """The serializer of the decide body for the form the request was opened with.

    The form comes from the request, never from the body, so a body of another form is
    refused as invalid.
    """
    if approval.response_type == ApprovalResponseType.TEXT:
        return TextAnswerSerializer(data=data)
    if approval.response_type == ApprovalResponseType.CHOICES:
        if approval.allow_multiple_choices:
            return SeveralChoicesAnswerSerializer(data=data, options=approval.choices)
        return OneChoiceAnswerSerializer(data=data, options=approval.choices)
    return ApprovalDecisionSerializer(data=data)


class StopWaitingSessionsSerializer(serializers.Serializer):
    """The caller agrees that the flow change stops the flow's sessions waiting for approval."""

    stop_waiting_sessions = serializers.BooleanField(default=False)
