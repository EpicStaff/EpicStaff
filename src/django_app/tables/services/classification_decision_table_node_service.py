from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone
from rbac.authorship import LAST_EDIT_TRACKER_CONTEXT_KEY, LastEditTracker
from tables.exceptions import ClassificationDecisionTableNodeNotFoundError
from tables.graph_collab.notifications import GraphEditNotifier
from tables.models.graph_models import ClassificationDecisionTableNode, Graph
from tables.serializers.model_serializers.node_serializers.flow_control_serializers import (
    ClassificationConditionGroupSectionSerializer,
    ClassificationConditionGroupSerializer,
    ClassificationDecisionTableNodeSerializer,
    ClassificationDecisionTablePromptSerializer,
)
from tables.services.checked_save_locks import lock_flow_for_node_save
from tables.services.classification_decision_table_node_children import (
    assert_distinct_section_ids,
    assert_unique_route_codes,
    sync_classification_decision_table_children,
)
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.flow_files import FlowFilesOfRun
from tables.services.machine_file_access.node_lock import (
    NODE_FILE_ACCESS_LOCK_CONTEXT_KEY,
    NodeFileAccessLock,
)
from tables.services.secrets.request_actor import actor_from_request
from tables.services.secrets.secret_use_checks import check_cdt_node_write

# The node's children, written next to its own fields and synced outside its serializer.
_CHILD_KEYS = ("condition_groups", "sections", "prompt_configs")


@dataclass
class ExplanationsSaveResult:
    explanations: dict
    save_version: int


class ClassificationDecisionTableNodeService:
    @staticmethod
    def _split_children(data) -> tuple[dict, dict]:
        """Return the node's own fields, and its raw children by key (None when left out)."""
        node_data = data.copy()
        children = {key: node_data.pop(key, None) for key in _CHILD_KEYS}
        return node_data, children

    def create_or_update(
        self,
        serializer: ClassificationDecisionTableNodeSerializer,
        children: dict,
        *,
        partial: bool = False,
        request=None,
    ) -> tuple[ClassificationDecisionTableNode, list | None]:
        """Save a node with its children.

        Must run inside a transaction: an update locks the node's flow and re-reads the
        node first, so its secret Use and file access checks judge the stored node. An
        update of a node locked for the caller (`NodeFileAccessLock`) is compared once its
        children are written too.

        Args:
            serializer: The node's serializer over the node's own fields
                (`_split_children`), already validated, its flow already checked by
                the caller.
            children: The raw children by key, as `_split_children` returns them.
        """
        instance = serializer.instance
        node_lock = None
        if instance is not None:
            lock_flow_for_node_save(instance, serializer.context)
            # The children are written after the serializer: the lock compares the node
            # once they are.
            node_lock = NodeFileAccessLock(
                _ceiling_for_request(request), FlowFilesOfRun(instance.graph_id)
            )
            serializer.context[NODE_FILE_ACCESS_LOCK_CONTEXT_KEY] = node_lock
        raw_condition_groups = children["condition_groups"]
        raw_sections = children["sections"]
        raw_prompt_configs = children["prompt_configs"]

        # One tracker spans the node and its children, which are synced outside the
        # serializer, so a children-only change still edits the node.
        last_edit_tracker = LastEditTracker(request.user) if request is not None else None
        if last_edit_tracker is not None:
            serializer.context[LAST_EDIT_TRACKER_CONTEXT_KEY] = last_edit_tracker

        prompt_configs_data = self._validate_children(
            serializer_class=ClassificationDecisionTablePromptSerializer,
            raw=raw_prompt_configs,
            request=request,
        )
        sections_data = self._validate_children(
            serializer_class=ClassificationConditionGroupSectionSerializer,
            raw=raw_sections,
            request=request,
        )
        if sections_data is not None:
            assert_distinct_section_ids(sections_data)
        condition_groups_data = self._validate_children(
            serializer_class=ClassificationConditionGroupSerializer,
            raw=raw_condition_groups,
            request=request,
        )
        if condition_groups_data is not None:
            assert_unique_route_codes(condition_groups_data)

        # After every validation, so a malformed payload reports its own errors first. The
        # node's picks of Flow files are checked as the serializer saves them.
        check_cdt_node_write(actor_from_request(request), instance, serializer.validated_data)

        node = serializer.save()

        children_untouched = (
            partial
            and condition_groups_data is None
            and prompt_configs_data is None
            and sections_data is None
        )
        if not children_untouched:
            sync_classification_decision_table_children(
                node,
                prompt_configs_data=prompt_configs_data,
                condition_groups_data=condition_groups_data,
                sections_data=sections_data,
            )

        if node_lock is not None:
            node_lock.assert_locked_nodes_unchanged()
        if last_edit_tracker is not None:
            last_edit_tracker.finish()
        return node, None if children_untouched else condition_groups_data

    @staticmethod
    def _validate_children(serializer_class, raw, request):
        """Field-level validation only; prompt resolution happens later in sync.
        Returns None if raw is None (untouched), else the validated list
        (including [] to remove all)."""
        if raw is None:
            return None
        child = serializer_class(data=raw, many=True, partial=True, context={"request": request})
        child.is_valid(raise_exception=True)
        return child.validated_data

    def save_explanations(
        self,
        node: ClassificationDecisionTableNode,
        *,
        explanations: dict,
        expected_save_version: int,
        user,
    ) -> ExplanationsSaveResult:
        """Replace the node's `metadata["explanations"]` and nothing else.

        Versioned like a bulk save: the flow's `save_version` must equal
        `expected_save_version`, and a success bumps it and tells the flow's open
        editors once the transaction commits. Every other metadata key, and every
        other field of the node, is left as stored. No version snapshot is taken.

        Args:
            node: Already resolved within the caller's organization; only its
                `pk` and `graph_id` are used.

        Raises:
            ClassificationDecisionTableNodeNotFoundError: The node was deleted meanwhile.
            GraphSaveVersionConflictError: The flow was saved since the caller loaded it.
        """
        graph_id = node.graph_id
        with transaction.atomic():
            # Graph row first, node row second: the order bulk save takes them in,
            # so the two cannot deadlock each other.
            new_save_version = Graph.increment_version_if_current(
                pk=graph_id, expected=expected_save_version
            )
            # Re-read under lock so a concurrent write to another metadata key is
            # kept rather than overwritten by the caller's copy.
            locked_node = (
                ClassificationDecisionTableNode.objects.select_for_update()
                .filter(pk=node.pk, graph_id=graph_id)
                .first()
            )
            if locked_node is None:
                raise ClassificationDecisionTableNodeNotFoundError(node.pk)
            locked_node.metadata = {**(locked_node.metadata or {}), "explanations": explanations}
            locked_node.save(update_fields=["metadata", "updated_at"])

            transaction.on_commit(
                lambda: GraphEditNotifier.notify_graph_saved(
                    graph_id=graph_id,
                    new_save_version=new_save_version,
                    user=user,
                    saved_at=timezone.now().isoformat(),
                ),
                # The save is already committed; a failed broadcast must not turn it into a 500.
                robust=True,
            )

        return ExplanationsSaveResult(explanations=explanations, save_version=new_save_version)
