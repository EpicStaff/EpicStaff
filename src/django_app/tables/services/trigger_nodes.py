"""Trigger nodes (webhook, Telegram, schedule): who may write them, and where they are.

Which node types are triggers is declared once, by `starts_runs` in the bulk-save
NODE_TYPE_REGISTRY; everything here derives from it. A trigger node starts flow runs
by itself, so writing one — directly, by copying, importing or restoring a flow
that holds one, or by restoring a recycle-bin item that brings one back — requires
Run (USE) on flows (`TriggerNodeAccess`, shared as `trigger_node_access`).
`TriggerNodeInspector` answers whether a source holds a trigger node, and which
flows hold one on a webhook trigger. The module-level functions answer whether
running a piece of code needs USE because a trigger node owns it.
"""

from collections.abc import Iterable

from django.db.models import Model, Q, QuerySet
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType
from tables.exceptions import (
    FlowWithTriggerNodesRequiresUsePermissionError,
    TriggerNodesRequireUsePermissionError,
)
from tables.import_export.enums import EntityType
from tables.import_export.strategies.nodes.node_maps import NODE_RELATIONS
from tables.models import Graph, GraphVersion, PythonCode, Secret, WebhookTrigger
from tables.services.graph_bulk_save_service.registry import (
    TRIGGER_NODE_LIST_KEYS,
    TRIGGER_NODE_MODELS,
)
from tables.services.recycle_bin.registry import bin_resource_for

# The trigger node types as an export file or a version snapshot names them, in a
# node's `node_type` (full flow export, snapshot) or as a top-level key (partial export).
TRIGGER_NODE_TYPES: frozenset[str] = frozenset(
    node_type
    for node_type, relation_name in NODE_RELATIONS.items()
    if relation_name in TRIGGER_NODE_LIST_KEYS
)

_FLOW = kind_for("flow")


class TriggerNodeAccess:
    """Who may write trigger nodes: the Run (USE) gates around them.

    Writing into a flow that exists asks Run on that flow; a flow that a copy or an
    import creates has no actions of its own yet, so it asks Run in the permissions for new
    flows. The resolver decides; superadmin passes through it, never
    through a check here.
    """

    def __init__(self, resolver: PermissionResolver | None = None):
        self._resolver = resolver or PermissionResolver()

    def assert_may_write(self, user, flow: Graph) -> None:
        """Assert `user` may create or edit trigger nodes in `flow`.

        For the bulk flow save and the trigger node endpoints, after the flow's own
        View and Edit checks. Deleting a trigger node needs no Run: it stops runs.

        Raises:
            OrgMembershipRequiredError (403): `user` is not a member of the flow's org.
            OrgDeactivatedError (403): `user` is a member of that org and it is inactive.
            TriggerNodesRequireUsePermissionError (403): the role lacks Run on `flow`.
        """
        self.assert_run_on_every_flow(user, flow.org_id, Graph.objects.filter(pk=flow.pk))

    def assert_may_edit_shared_webhook(self, user, webhook_trigger: WebhookTrigger) -> None:
        """Assert `user` may change a webhook trigger the trigger nodes of several flows may use.

        Changing its auth or path can bring those nodes live, so it is a trigger-node
        write on every flow using it, all or nothing. A trigger no live node uses passes.

        Raises:
            TriggerNodesRequireUsePermissionError (403): the role lacks Run on a flow
                using the trigger; names the flows the caller can view, tells only that others exist.
        """
        self.assert_run_on_every_flow(
            user,
            webhook_trigger.org_id,
            TriggerNodeInspector.graphs_attached_to_webhook_trigger(webhook_trigger),
        )

    def assert_may_recreate(self, effective_permissions: EffectivePermissions) -> None:
        """Assert the caller may copy or import a flow that holds trigger nodes.

        Call it only once the source is known to hold a trigger node, before writing.
        For callers that already hold resolved permissions (the import services).

        Raises:
            FlowWithTriggerNodesRequiresUsePermissionError (403): Run is not in the
                role's permissions for new flows.
        """
        if not effective_permissions.can_by_default(ResourceType.FLOWS, Permission.USE):
            raise FlowWithTriggerNodesRequiresUsePermissionError()

    def assert_user_may_recreate(self, user, org_id: int) -> None:
        """Resolve `user` in `org_id`, then apply `assert_may_recreate`."""
        self.assert_may_recreate(self._resolver.resolve(user=user, org_id=org_id))

    def assert_user_may_restore(self, user, org_id: int, root: Model) -> None:
        """Assert `user` may restore the recycle-bin `root` of `org_id`.

        Call it on the binned row, before restoring it. A restore that brings no
        trigger node back or live (`TriggerNodeInspector.restore_brings_back_any`)
        resolves nothing and always passes. What it asks otherwise is the root's
        bin resource's (`BinResource._assert_may_restore_trigger_nodes`): a flow asks
        Run on itself; a webhook trigger reconnects the live trigger nodes of the flows
        using it, as editing it does, so it asks what an edit asks
        (`assert_may_edit_shared_webhook`); any other root asks `assert_user_may_recreate`.

        Raises:
            FlowWithTriggerNodesRequiresUsePermissionError (403): the restore brings
                trigger nodes back and the role lacks Run on the flow, or by default.
            TriggerNodesRequireUsePermissionError (403): the restored webhook trigger
                would reconnect a flow the role lacks Run on, all or nothing; names the
                flows the caller can view and tells only that others exist.
        """
        if not TriggerNodeInspector.restore_brings_back_any(root):
            return
        resource_check = bin_resource_for(type(root))._assert_may_restore_trigger_nodes
        if resource_check is None:
            self.assert_user_may_recreate(user, org_id)
        else:
            resource_check(user, org_id, root)

    def _assert_may_restore_flow(self, user, org_id: int, flow: Graph) -> None:
        self._assert_may_recreate_into(self._entity_resolver(user, org_id), flow)

    def _assert_may_restore_webhook_trigger(
        self, user, org_id: int, webhook_trigger: WebhookTrigger
    ) -> None:
        self.assert_run_on_every_flow(
            user, org_id, TriggerNodeInspector.graphs_attached_to_webhook_trigger(webhook_trigger)
        )

    # NOTE: private until a public name is approved (proposed: `assert_may_recreate_into`);
    # version restore, the replacing import and the partial import ask it.
    def _assert_may_recreate_into(self, resolver: EntityPermissionResolver, flow: Graph) -> None:
        """Assert the caller may bring trigger nodes back into `flow`, which exists already.

        A version restore, an import replacing the flow, a partial import into it and
        a recycle-bin restore of it: the trigger nodes land in this very flow, so Run on
        it decides, not the permissions for new items. Call it once the source is known to hold a
        trigger node, after the flow's own checks.

        Args:
            resolver: The caller's resolver in the flow's organization.

        Raises:
            FlowWithTriggerNodesRequiresUsePermissionError (403): the caller lacks Run
                on `flow`.
        """
        # Read through the base manager: a binned flow has no actions while in the bin,
        # yet its own rule stays with it and is what it has again once restored.
        flow_row = Graph._base_manager.filter(pk=flow.pk)
        if not resolver.accessible(_FLOW, Permission.USE, flow_row).exists():
            raise FlowWithTriggerNodesRequiresUsePermissionError()

    def _entity_resolver(self, user, org_id: int) -> EntityPermissionResolver:
        return EntityPermissionResolver(self._resolver.resolve(user=user, org_id=org_id), org_id)

    # NOTE: public name provisional, waiting for approval.
    def assert_run_on_every_flow(self, user, org_id: int, flows: QuerySet[Graph]) -> None:
        """Assert `user` holds Run on every one of `flows`, all or nothing.

        For a change that can bring the trigger nodes of several flows live at once: a
        shared webhook trigger, or a secret those nodes authenticate with. A flow the
        caller cannot view is never named nor counted.

        Raises:
            OrgMembershipRequiredError (403): `user` is not a member of `org_id`.
            TriggerNodesRequireUsePermissionError (403): the role lacks Run on a flow;
                names the flows the caller can view, tells only that others exist.
        """
        self._entity_resolver(user, org_id).assert_can_on_every(
            _FLOW, flows, Permission.USE, refusal=TriggerNodesRequireUsePermissionError
        )


trigger_node_access = TriggerNodeAccess()


# (model, field) for every WebhookTrigger foreign key on a trigger node type.
_TRIGGER_NODE_WEBHOOK_TRIGGER_FIELDS: tuple[tuple[type, str], ...] = tuple(
    (model, field.name)
    for model in TRIGGER_NODE_MODELS
    for field in model._meta.get_fields()
    if field.many_to_one and field.related_model is WebhookTrigger
)


# (model, field) for every Secret foreign key on a trigger node type.
_TRIGGER_NODE_SECRET_FIELDS: tuple[tuple[type, str], ...] = tuple(
    (model, field.name)
    for model in TRIGGER_NODE_MODELS
    for field in model._meta.get_fields()
    if field.many_to_one and field.related_model is Secret
)


class TriggerNodeInspector:
    """Whether a source holds a trigger node, one question per source shape.

    Stateless: a stored flow, a stored webhook trigger, a list of exported node
    entries, one exported flow or version snapshot, or a full import file. For a
    webhook trigger it also names the flows holding those nodes.
    """

    @staticmethod
    def has_any_in_graph(graph: Graph) -> bool:
        """Return whether a stored flow has a live trigger node.

        Uses the graph's prefetched node lists when present; otherwise one EXISTS query
        per trigger node type, stopping at the first hit.
        """
        return any(
            getattr(graph, relation_name).exists() for relation_name in TRIGGER_NODE_LIST_KEYS
        )

    @classmethod
    def restore_brings_back_any(cls, root: Model) -> bool:
        """Return whether restoring the binned `root` brings a trigger node back or live.

        Two ways: a trigger node binned in the root's batch comes back with it (a
        flow's own nodes, which `has_any_in_graph` can't see while they are binned),
        and a webhook trigger reconnects the live trigger nodes that kept their link
        to it, as updating it would. One EXISTS query per trigger node type, plus
        `has_any_attached_to_webhook_trigger` for a webhook trigger.
        """
        # A version binned with its flow shares the flow's batch, but restoring it brings
        # back only the version: no node.
        if isinstance(root, GraphVersion):
            return False
        batch = root.soft_delete_batch
        # A root binned before batches existed can't be restored (NotInRecycleBinError),
        # and filtering on a null batch would match every such row.
        if batch is not None and any(
            model.all_objects.filter(soft_delete_batch=batch, active=False).exists()
            for model in TRIGGER_NODE_MODELS
        ):
            return True
        return isinstance(root, WebhookTrigger) and cls.has_any_attached_to_webhook_trigger(root)

    @staticmethod
    def has_any_attached_to_webhook_trigger(webhook_trigger: WebhookTrigger) -> bool:
        """Return whether a live trigger node receives deliveries through this trigger.

        Changing such a trigger's auth, path or switch can bring those nodes live, so
        it is a trigger-node write. Soft-deleted nodes don't count. One EXISTS query
        per trigger node type that can point at a webhook trigger.
        """
        return any(
            model.objects.filter(**{field_name: webhook_trigger}).exists()
            for model, field_name in _TRIGGER_NODE_WEBHOOK_TRIGGER_FIELDS
        )

    @staticmethod
    def graphs_attached_to_webhook_trigger(webhook_trigger: WebhookTrigger) -> QuerySet[Graph]:
        """Return the live flows of the trigger's org with a live trigger node on this trigger.

        Each flow appears once, however many of its trigger nodes use the trigger.
        Soft-deleted flows and nodes don't count. Unevaluated and unordered: one
        query per evaluation, each node type joined in as an `IN` subquery.
        """
        # Starts as match-nothing: an empty Q() would match every flow of the org if no
        # trigger node type pointed at a webhook trigger.
        attached_to_trigger = Q(pk__in=[])
        for model, field_name in _TRIGGER_NODE_WEBHOOK_TRIGGER_FIELDS:
            attached_to_trigger |= Q(
                id__in=model.objects.filter(**{field_name: webhook_trigger}).values("graph_id")
            )
        return Graph.objects.filter(attached_to_trigger, org_id=webhook_trigger.org_id)

    # NOTE: public name provisional, waiting for approval.
    @staticmethod
    def graphs_using_secret(secret: Secret) -> QuerySet[Graph]:
        """Return the live flows of the secret's org whose live trigger nodes authenticate with it.

        A trigger node uses a secret as its own field (a Telegram bot API key) or through
        the auth of the webhook trigger it receives deliveries from (a webhook key, a
        Telegram `secret_token`); a webhook trigger in the recycle bin counts too, as its
        restore reconnects the nodes with the value. Changing the value re-keys those
        nodes. Unevaluated and unordered: one query per evaluation.
        """
        # Starts as match-nothing, like `graphs_attached_to_webhook_trigger`.
        using_secret = Q(pk__in=[])
        for model, field_name in _TRIGGER_NODE_WEBHOOK_TRIGGER_FIELDS:
            using_secret |= Q(
                id__in=model.objects.filter(**{f"{field_name}__auth__secret": secret}).values(
                    "graph_id"
                )
            )
        for model, field_name in _TRIGGER_NODE_SECRET_FIELDS:
            using_secret |= Q(
                id__in=model.objects.filter(**{field_name: secret}).values("graph_id")
            )
        return Graph.objects.filter(using_secret, org_id=secret.org_id)

    @staticmethod
    def has_any_in_node_entries(node_entries: Iterable[dict]) -> bool:
        """Return whether any exported node entry, tagged with its `node_type`, is a trigger."""
        return any(node.get("node_type") in TRIGGER_NODE_TYPES for node in node_entries)

    @classmethod
    def has_any_in_flow_entry(cls, flow_entry: dict) -> bool:
        """Return whether one exported flow, or a version snapshot, holds a trigger node."""
        return cls.has_any_in_node_entries(flow_entry.get("nodes", []))

    @classmethod
    def has_any_in_export(cls, export_data: dict) -> bool:
        """Return whether a full import file holds a trigger node, in any flow or loose.

        `ImportService` imports both: the flows under `Flow` (subflows included) and any
        top-level node list. A partial import imports only its collected node entries,
        so it judges those with `has_any_in_node_entries` instead.
        """
        if any(export_data.get(node_type) for node_type in TRIGGER_NODE_TYPES):
            return True
        return any(
            cls.has_any_in_flow_entry(flow) for flow in export_data.get(EntityType.GRAPH, [])
        )


def is_trigger_node_model(model: type) -> bool:
    """Return whether `model` is a trigger node type; running its code needs FLOWS.USE."""
    return model in TRIGGER_NODE_MODELS


# (model, field) for every PythonCode foreign key on a trigger node type.
_TRIGGER_NODE_PYTHON_CODE_FIELDS: tuple[tuple[type, str], ...] = tuple(
    (model, field.name)
    for model in TRIGGER_NODE_MODELS
    for field in model._meta.get_fields()
    if field.many_to_one and field.related_model is PythonCode
)


# NOTE: private until a public name is approved; run-python-code reads both.
# How a PythonCode reaches the flow of each node type that can hold one.
_PYTHON_CODE_HOLDER_FLOW_PATHS: tuple[str, ...] = (
    "pythonnode__graph",
    "webhooktriggernode__graph",
    "cdt_pre_nodes__graph",
    "cdt_post_nodes__graph",
)


def _flow_ids_holding_python_code(python_code_id: int) -> set[int]:
    """Return the ids of the flows whose nodes hold this PythonCode, in one query."""
    rows = PythonCode.objects.filter(pk=python_code_id).values_list(*_PYTHON_CODE_HOLDER_FLOW_PATHS)
    return {flow_id for row in rows for flow_id in row if flow_id is not None}


def trigger_node_owns_python_code(python_code_id: int, org_id: int) -> bool:
    """Return whether a live trigger node in `org_id` holds this PythonCode.

    Running such code needs FLOWS.USE however the request names it, by the code's id
    or by the node's code slot. One EXISTS query per trigger PythonCode field.
    """
    return any(
        model.objects.filter(graph__org_id=org_id, **{field_name: python_code_id}).exists()
        for model, field_name in _TRIGGER_NODE_PYTHON_CODE_FIELDS
    )
