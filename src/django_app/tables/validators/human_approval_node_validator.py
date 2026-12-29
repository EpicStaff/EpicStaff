from collections.abc import Iterable

from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail
from utils.graph_utils import node_label

from tables.exceptions import HumanApprovalNodeRunValidationError
from tables.models import Graph, HumanApprovalNode, SubGraphNode
from tables.models.base_models import BaseGlobalNode
from tables.services.approvals.approver_directory import OrgApproverDirectory

MESSAGE_MAX_LENGTH = 5000
MAX_APPROVERS = 20
MIN_CHOICES = 2
MAX_CHOICES = 20
CHOICE_MAX_LENGTH = 200
MIN_TIMEOUT_SECONDS = 60
MAX_TIMEOUT_SECONDS = 30 * 24 * 60 * 60

INLINE_SUBFLOW_REFUSAL_CODE = "human_node_in_inline_subflow"
INLINE_SUBFLOW_REFUSAL_MESSAGE = "A Human approval node cannot run inside an inline subflow."


class HumanApprovalNodeValidator:
    """Checks the settings a Human approval node is saved with, and that it can run.

    Every problem in the settings is reported under the field it belongs to, with the code
    the editor shows it by; an approver id that repeats another is dropped silently. A node
    may be saved without approvers or a message; only a run needs an active approver.
    """

    def validate(
        self,
        *,
        graph: Graph,
        message: str,
        approver_user_ids: list[int],
        choices: list[str] | None,
        timeout_enabled: bool,
        timeout_seconds: int | None,
        routes: dict[str, int | None],
    ) -> list[int]:
        """Return the approver ids without repeats, in the order given.

        Args:
            choices: The options of a Choices form; None for the other forms.
            timeout_seconds: The wait; checked only when `timeout_enabled`.
            routes: Each route field of the node's form and the node id it holds.

        Raises:
            serializers.ValidationError: Field-keyed problems.
        """
        errors: dict[str, list[ErrorDetail]] = {}

        if len(message) > MESSAGE_MAX_LENGTH:
            errors["message"] = [
                ErrorDetail(
                    f"The message can have at most {MESSAGE_MAX_LENGTH} characters.",
                    code="max_length",
                )
            ]

        user_ids = list(dict.fromkeys(approver_user_ids))
        approver_errors = []
        if len(user_ids) > MAX_APPROVERS:
            approver_errors.append(
                ErrorDetail(f"A node can have at most {MAX_APPROVERS} approvers.", code="too_many")
            )
        member_ids = OrgApproverDirectory(graph.org_id).active_member_ids(user_ids)
        approver_errors.extend(
            ErrorDetail(
                f"User {user_id} is not an active member of this organization.",
                code="not_member",
            )
            for user_id in user_ids
            if user_id not in member_ids
        )
        if approver_errors:
            errors["approver_user_ids"] = approver_errors

        if choices is not None:
            choice_error = self._choice_error(choices)
            if choice_error is not None:
                errors["choices"] = [choice_error]

        if timeout_enabled:
            timeout_error = self.timeout_error(timeout_seconds)
            if timeout_error is not None:
                errors["timeout_seconds"] = [timeout_error]

        for field_name, node_id in routes.items():
            if node_id is not None and not self._is_node_of_graph(node_id, graph):
                errors[field_name] = [other_graph_error(node_id)]

        if errors:
            raise serializers.ValidationError(errors)
        return user_ids

    def validate_runnable(
        self,
        nodes: Iterable[HumanApprovalNode],
        *,
        active_approver_ids: set[int],
        flow_name: str | None = None,
    ) -> None:
        """Refuse a run when a node has no active approver, naming every such node.

        Args:
            active_approver_ids: The listed approvers who are active members of the
                flow's organization.
            flow_name: Names a subflow in the error; None for the flow the user ran.

        Raises:
            HumanApprovalNodeRunValidationError: Nobody could decide at one of the nodes.
        """
        node_labels = [
            node_label(node_name=node.node_name, node_number=node.node_number)
            for node in nodes
            if not self.has_active_approver(node, active_approver_ids)
        ]
        if node_labels:
            raise HumanApprovalNodeRunValidationError(node_labels=node_labels, flow_name=flow_name)

    @staticmethod
    def has_active_approver(node: HumanApprovalNode, active_approver_ids: set[int]) -> bool:
        return any(user.pk in active_approver_ids for user in node.approver_users.all())

    @staticmethod
    def _choice_error(choices: list[str]) -> ErrorDetail | None:
        if len(choices) < MIN_CHOICES:
            return ErrorDetail(f"Add at least {MIN_CHOICES} options.", code="required")
        if len(choices) > MAX_CHOICES:
            return ErrorDetail(f"A node can have at most {MAX_CHOICES} options.", code="too_many")
        if any(not choice.strip() or len(choice) > CHOICE_MAX_LENGTH for choice in choices):
            return ErrorDetail(
                f"Each option needs 1 to {CHOICE_MAX_LENGTH} characters.", code="invalid"
            )
        if len({choice.casefold() for choice in choices}) < len(choices):
            return ErrorDetail("Options must be different.", code="duplicate")
        return None

    @staticmethod
    def timeout_error(timeout_seconds: int | None) -> ErrorDetail | None:
        """The problem with the wait of a timeout that is on, or None; import checks it too."""
        if timeout_seconds is None:
            return ErrorDetail("Set how long to wait.", code="required")
        if timeout_seconds < MIN_TIMEOUT_SECONDS:
            return ErrorDetail("Wait at least 1 minute.", code="min_value")
        if timeout_seconds > MAX_TIMEOUT_SECONDS:
            return ErrorDetail("Wait at most 30 days.", code="max_value")
        return None

    @staticmethod
    def _is_node_of_graph(node_id: int, graph: Graph) -> bool:
        node = BaseGlobalNode.find_globally(node_id)
        return node is not None and node.graph_id == graph.id


def other_graph_error(node_id: int) -> ErrorDetail:
    """The error for a route to a node outside the graph; the same for a missing node."""
    return ErrorDetail(f'Invalid pk "{node_id}" - object does not exist.', code="other_graph")


def inline_subflow_refusal() -> ErrorDetail:
    return ErrorDetail(INLINE_SUBFLOW_REFUSAL_MESSAGE, code=INLINE_SUBFLOW_REFUSAL_CODE)


class InlineSubflowHumanNodeGuard:
    """A flow with a Human approval node may run as a subflow only in its own session.

    An inline subflow runs in its parent's session, which cannot pause and wait.
    """

    @staticmethod
    def is_used_inline(graph_id: int) -> bool:
        """Whether a live Subflow node runs flow `graph_id` inline."""
        return SubGraphNode.objects.filter(subgraph_id=graph_id, separate_session=False).exists()

    @staticmethod
    def has_human_node(graph_id: int) -> bool:
        return HumanApprovalNode.objects.filter(graph_id=graph_id).exists()
