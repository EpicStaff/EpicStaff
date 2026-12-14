from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail

from tables.models import Graph, HumanApprovalNode, SubGraphNode
from tables.models.base_models import BaseGlobalNode
from tables.services.approvals.approver_directory import OrgApproverDirectory

MESSAGE_MAX_LENGTH = 5000
MAX_APPROVERS = 20

INLINE_SUBFLOW_REFUSAL_CODE = "human_node_in_inline_subflow"
INLINE_SUBFLOW_REFUSAL_MESSAGE = "A Human approval node cannot run inside an inline subflow."


class HumanApprovalNodeValidator:
    """Checks the settings a Human approval node is saved with.

    Every problem is reported under the field it belongs to, with the code the editor
    shows it by; an approver id that repeats another is dropped silently.
    """

    def validate(
        self,
        *,
        graph: Graph,
        message: str,
        approver_user_ids: list[int],
        routes: dict[str, int | None],
    ) -> list[int]:
        """Return the approver ids without repeats, in the order given.

        Args:
            routes: Each route field and the node id it holds.

        Raises:
            serializers.ValidationError: Field-keyed problems.
        """
        errors: dict[str, list[ErrorDetail]] = {}

        if not message.strip():
            errors["message"] = [ErrorDetail("Write the message approvers see.", code="required")]
        elif len(message) > MESSAGE_MAX_LENGTH:
            errors["message"] = [
                ErrorDetail(
                    f"The message can have at most {MESSAGE_MAX_LENGTH} characters.",
                    code="max_length",
                )
            ]

        user_ids = list(dict.fromkeys(approver_user_ids))
        approver_errors = []
        if not user_ids:
            approver_errors.append(ErrorDetail("Add at least one approver.", code="required"))
        elif len(user_ids) > MAX_APPROVERS:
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

        for field_name, node_id in routes.items():
            if node_id is not None and not self._is_node_of_graph(node_id, graph):
                errors[field_name] = [other_graph_error(node_id)]

        if errors:
            raise serializers.ValidationError(errors)
        return user_ids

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
