"""A session paused at a Human approval node: its checkpoint, its requests and their approvers.

All three are direct children of `Session` (CASCADE), so the manager's raw retention
delete reaches each through its own `session_id` (see `src/shared/retention.py`).
"""

from django.db import models
from django.db.models.functions import Coalesce, NullIf
from django.utils import timezone


def _current_node_name() -> NullIf:
    return NullIf(models.F("node__node_name"), models.Value(""))


class SessionCheckpoint(models.Model):
    """The run state crew saved when the session paused; deleted when the session leaves the wait."""

    session = models.OneToOneField("Session", on_delete=models.CASCADE, related_name="checkpoint")
    encrypted_data = models.TextField()
    checkpoint_format = models.CharField(max_length=64)
    langgraph_version = models.CharField(max_length=64)
    crew_envelope = models.JSONField(default=dict)
    interrupt_id = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class ApprovalRequestQuerySet(models.QuerySet):
    def listing_member(self, *, org_id: int, user_id: int) -> "ApprovalRequestQuerySet":
        """Requests of organization `org_id`'s sessions that list user `user_id` as an approver."""
        return self.filter(session__graph__org_id=org_id).filter(
            models.Exists(
                ApprovalRecipient.objects.filter(request=models.OuterRef("pk"), user_id=user_id)
            )
        )

    def with_flow(self) -> "ApprovalRequestQuerySet":
        """Annotates `flow_id` and `flow_name` of the session's flow, and
        `current_node_name` (null when the node is gone or its name is blank).

        The session and flow rows are not loaded: they carry the run's variables, its
        final state and the canvas metadata.
        """
        return self.annotate(
            flow_id=models.F("session__graph_id"),
            flow_name=models.F("session__graph__name"),
            current_node_name=_current_node_name(),
        )

    def searching(self, text: str) -> "ApprovalRequestQuerySet":
        """Requests whose flow name, node name or message contains `text`, case-insensitive.

        The node name is the node's current name, else its runtime name at the pause. An
        empty `text` filters nothing.
        """
        if not text:
            return self
        return self.alias(
            searched_node_name=Coalesce(_current_node_name(), models.F("runtime_node_name"))
        ).filter(
            models.Q(session__graph__name__icontains=text)
            | models.Q(searched_node_name__icontains=text)
            | models.Q(message__icontains=text)
        )


class ApprovalResponseType(models.TextChoices):
    """The form an approver answers a Human approval node with."""

    BOOLEAN = "boolean"
    CHOICES = "choices"
    TEXT = "text"


class ApprovalRequest(models.Model):
    """One visit of a session to a Human approval node, and its outcome.

    The node's form (`response_type`, `choices`, `allow_multiple_choices`,
    `allow_other_answer`) is copied at the pause, so an edit of the node does not change
    what an open request asks for.
    """

    objects = ApprovalRequestQuerySet.as_manager()

    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"
        ANSWERED = "answered"
        TIMED_OUT = "timed_out"
        CANCELLED = "cancelled"

    # Decided outcomes that send the session back to crew; a cancelled request never does.
    RESUMABLE_STATUSES = (Status.APPROVED, Status.REJECTED, Status.ANSWERED, Status.TIMED_OUT)

    session = models.ForeignKey(
        "Session", on_delete=models.CASCADE, related_name="approval_requests"
    )
    # The id LangGraph gives the interrupt; a pause crew retries is keyed on it.
    interrupt_id = models.CharField(max_length=255)
    node = models.ForeignKey(
        "HumanApprovalNode",
        on_delete=models.SET_NULL,
        null=True,
        default=None,
        related_name="approval_requests",
    )
    runtime_node_name = models.CharField(max_length=255)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.PENDING)
    message = models.TextField()
    response_type = models.CharField(
        max_length=16, choices=ApprovalResponseType.choices, default=ApprovalResponseType.BOOLEAN
    )
    choices = models.JSONField(default=list)
    allow_multiple_choices = models.BooleanField(default=False)
    allow_other_answer = models.BooleanField(default=False)
    decision = models.JSONField(null=True, default=None)
    decided_by_user = models.ForeignKey(
        "tables.User",
        on_delete=models.SET_NULL,
        null=True,
        default=None,
        related_name="+",
    )
    decision_comment = models.TextField(null=True, blank=True, default=None)
    expires_at = models.DateTimeField(null=True, default=None)
    created_at = models.DateTimeField(default=timezone.now)
    decided_at = models.DateTimeField(null=True, default=None)
    resume_attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "interrupt_id"], name="unique_approval_request_interrupt"
            ),
        ]
        indexes = [
            # For the expiry sweep: the condition matches EXPIRED_REQUESTS_SQL in
            # shared/session_sweep_queries.py, so Postgres can use it there.
            models.Index(
                fields=["expires_at"],
                name="approval_request_open_deadline",
                condition=models.Q(status="pending", expires_at__isnull=False),
            ),
        ]


class ApprovalRecipient(models.Model):
    """A member listed as an approver of a request; `user` is null once the account is deleted."""

    session = models.ForeignKey(
        "Session", on_delete=models.CASCADE, related_name="approval_recipients"
    )
    request = models.ForeignKey(
        ApprovalRequest, on_delete=models.CASCADE, related_name="recipients"
    )
    user = models.ForeignKey(
        "tables.User",
        on_delete=models.SET_NULL,
        null=True,
        default=None,
        related_name="+",
    )
