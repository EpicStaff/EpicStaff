"""Who may change the approvers of Human approval nodes: the gate around them.

Approvers decide how a flow runs, so every write that adds or changes a node's approver
set needs Run (USE) on the flow the approvers land in, as `TriggerNodeAccess` asks for
trigger nodes: a flow that exists asks Run on that very flow; a flow that a copy, an
import or a version creates has no actions of its own yet, so it asks Run in the
permissions for new flows. Picking approvers means seeing the org's members, so it also
needs READ on memberships. A new node with approvers counts as a change; the same set in
another order does not; deleting a node does not. Every path that writes approvers (bulk
save, flow import and import over an existing flow, paste, version restore, flow from a
version, flow copy, recycle-bin restore) calls one `assert_*` method of
`ApproverChangeAccess` before it writes anything.
"""

from collections.abc import Iterable

from django.db.models import Model
from import_export.enums import EntityType
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType
from tables.exceptions import (
    ApproversNeedMemberViewPermissionError,
    ApproversNeedRunPermissionError,
)
from tables.import_export.serializers.human_approval_node import (
    APPROVER_MEMBER_EMAILS_FIELD,
    approver_member_emails_of,
)
from tables.models import Graph, GraphVersion, HumanApprovalNode
from tables.services.approvals.approver_directory import OrgApproverDirectory

HUMAN_APPROVAL_NODE_TYPE = EntityType.HUMAN_APPROVAL_NODE.value

_FLOW = kind_for("flow")


class ApproverChangeAccess:
    """The Run and memberships:READ gate for approver changes.

    Every refusal is `ApproversNeedRunPermissionError` (Run is missing; wins when both
    are) or `ApproversNeedMemberViewPermissionError` (403 both). The resolver decides,
    superadmin included.
    """

    def __init__(self, resolver: PermissionResolver | None = None):
        self._resolver = resolver or PermissionResolver()

    def assert_may_save(self, user, graph: Graph, human_node_payloads: list[dict]) -> None:
        """Assert `user` may write these bulk-save Human node items into `graph`.

        An item with an `id` of a node of `graph` is compared with the stored set; any
        other item is a new node. One query for the stored sets, and the resolver only
        when something changed; then Run on `graph` decides.
        """
        if not human_node_payloads:
            return
        stored = self._stored_approver_ids_by_node_id(graph)
        for item in human_node_payloads:
            incoming = self._as_id_set(item.get("approver_user_ids") or [])
            if incoming != stored.get(item.get("id"), frozenset()):
                self._assert_may_change_in_flows(
                    self._entity_resolver(user, graph.org_id), {graph.pk}
                )
                return

    def assert_may_import(
        self, effective_permissions: EffectivePermissions, export_data: dict
    ) -> None:
        """Assert the caller may import a full export file without replacing anything.

        Every flow of such a file is a new one, so Run in the permissions for new flows
        decides. A replacing import is decided flow by flow by `GraphStrategy`
        (`assert_may_replace_flow`, `assert_user_may_import_new_flow`). Any Human node
        entry that lists an approver email counts, member of the org or not: comparing
        the file with the org's members would let a refused caller learn who is a member
        from whether the import is refused.
        """
        if self._export_lists_any_approver(export_data):
            self._assert_may_create_with(effective_permissions)

    def assert_user_may_import(self, user, export_data: dict, org_id: int) -> None:
        """Resolve `user` in `org_id` only when needed, then apply `assert_may_import` (import jobs)."""
        if self._export_lists_any_approver(export_data):
            self._assert_user_may_create_with(user, org_id)

    def assert_user_may_import_new_flow(self, user, org_id: int, flow_entry: dict) -> None:
        """Assert `user` may import one exported flow as a new flow of `org_id`.

        Counts approver emails as `assert_may_import` does; Run in the permissions for
        new flows decides.
        """
        if self._lists_any_approver(flow_entry.get("nodes", [])):
            self._assert_user_may_create_with(user, org_id)

    def assert_may_replace_flow(
        self, resolver: EntityPermissionResolver, flow: Graph, flow_entry: dict
    ) -> None:
        """Assert the caller may import `flow_entry` over `flow`, which exists already.

        Counts approver emails as `assert_may_import` does; the approvers land in this
        very flow, so Run on it decides.

        Args:
            resolver: The caller's resolver in the flow's organization.
        """
        if self._lists_any_approver(flow_entry.get("nodes", [])):
            self._assert_may_change_in_flows(resolver, {flow.pk})

    def assert_may_paste(
        self, resolver: EntityPermissionResolver, flow: Graph, node_entries: list[dict]
    ) -> None:
        """Assert the caller may paste these exported node entries (a partial import) into `flow`.

        Any Human node entry that lists an approver email counts, as in
        `assert_may_import`; Run on `flow` decides.

        Args:
            resolver: The caller's resolver in the flow's organization.
        """
        if self._lists_any_approver(node_entries):
            self._assert_may_change_in_flows(resolver, {flow.pk})

    def assert_user_may_create_from_snapshot(self, user, snapshot: dict, org_id: int) -> None:
        """Assert `user` may create a new flow of `org_id` from a version snapshot.

        Counts only approvers who are active members of `org_id`: the caller cannot write
        the snapshot, so its emails tell them nothing about the org's members. Run in the
        permissions for new flows decides.
        """
        snapshot_nodes = self._human_node_entries(snapshot.get("nodes", []))
        if snapshot_nodes and self._member_ids_by_email(snapshot_nodes, org_id):
            self._assert_user_may_create_with(user, org_id)

    def assert_user_may_restore_snapshot(self, user, graph: Graph, snapshot: dict) -> None:
        """Assert `user` may restore `snapshot` onto `graph`, compared per node.

        A restore keeps the version's node uuids, so a snapshot node is compared with the
        live node of the same uuid; one with no live match is a new node. Run on `graph`
        decides.
        """
        snapshot_nodes = self._human_node_entries(snapshot.get("nodes", []))
        if not snapshot_nodes:
            return
        ids_by_email = self._member_ids_by_email(snapshot_nodes, graph.org_id)
        live = self._stored_approver_ids_by_node_uuid(graph)
        for node in snapshot_nodes:
            restored = self._mapped_ids(node, ids_by_email)
            if restored != live.get(str(node.get("uuid")), frozenset()):
                self._assert_may_change_in_flows(
                    self._entity_resolver(user, graph.org_id), {graph.pk}
                )
                return

    def assert_user_may_copy(self, user, graph: Graph) -> None:
        """Assert `user` may copy `graph`; the copy, a new flow, keeps every node's approvers."""
        if HumanApprovalNode.objects.filter(graph=graph, approver_users__isnull=False).exists():
            self._assert_user_may_create_with(user, graph.org_id)

    def assert_user_may_restore(self, user, org_id: int, root: Model) -> None:
        """Assert `user` may restore the recycle-bin `root`; its batch brings its nodes back.

        The nodes come back into their own flows, so Run on every flow holding a node
        with approvers in the batch decides (a binned flow judged as if restored).
        """
        # A version binned with its flow shares the flow's batch, but restoring it brings
        # back only the version: no node.
        if isinstance(root, GraphVersion):
            return
        batch = root.soft_delete_batch
        # A null batch would match every row binned before batches existed.
        if batch is None:
            return
        flow_ids = set(
            HumanApprovalNode.all_objects.filter(
                soft_delete_batch=batch, active=False, approver_users__isnull=False
            ).values_list("graph_id", flat=True)
        )
        if flow_ids:
            self._assert_may_change_in_flows(self._entity_resolver(user, org_id), flow_ids)

    @staticmethod
    def _assert_may_change_in_flows(resolver: EntityPermissionResolver, flow_ids: set[int]) -> None:
        """Assert Run on every one of the flows, then READ on memberships.

        Read through the base manager: a binned flow has no actions while in the bin,
        yet its own rule stays with it and is what it has again once restored.
        """
        flows = Graph._base_manager.filter(pk__in=flow_ids)
        if resolver.accessible(_FLOW, Permission.USE, flows).count() != len(flow_ids):
            raise ApproversNeedRunPermissionError()
        if not resolver.passes_resource_type_gate(ResourceType.MEMBERSHIPS, Permission.READ):
            raise ApproversNeedMemberViewPermissionError()

    @staticmethod
    def _assert_may_create_with(effective_permissions: EffectivePermissions) -> None:
        """Assert Run in the permissions for new flows, then READ on memberships."""
        if not effective_permissions.can_by_default(ResourceType.FLOWS, Permission.USE):
            raise ApproversNeedRunPermissionError()
        if not effective_permissions.can(ResourceType.MEMBERSHIPS, Permission.READ):
            raise ApproversNeedMemberViewPermissionError()

    def _assert_user_may_create_with(self, user, org_id: int) -> None:
        self._assert_may_create_with(self._resolver.resolve(user=user, org_id=org_id))

    def _entity_resolver(self, user, org_id: int) -> EntityPermissionResolver:
        return EntityPermissionResolver(self._resolver.resolve(user=user, org_id=org_id), org_id)

    @classmethod
    def _export_lists_any_approver(cls, export_data: dict) -> bool:
        # The loose node lists and every flow's nodes, as ImportService imports both.
        node_entries = [
            *export_data.get(HUMAN_APPROVAL_NODE_TYPE, []),
            *(
                node
                for flow in export_data.get(EntityType.GRAPH, [])
                for node in flow.get("nodes", [])
            ),
        ]
        return cls._lists_any_approver(node_entries)

    @classmethod
    def _lists_any_approver(cls, node_entries: Iterable[dict]) -> bool:
        return any(
            approver_member_emails_of(node) for node in cls._human_node_entries(node_entries)
        )

    @staticmethod
    def _human_node_entries(node_entries: Iterable[dict]) -> list[dict]:
        # A partial export lists loose entries without `node_type`; the caller tags them.
        return [
            node
            for node in node_entries
            if node.get("node_type", HUMAN_APPROVAL_NODE_TYPE) == HUMAN_APPROVAL_NODE_TYPE
            and APPROVER_MEMBER_EMAILS_FIELD in node
        ]

    @staticmethod
    def _member_ids_by_email(node_entries: list[dict], org_id: int) -> dict[str, int]:
        return OrgApproverDirectory(org_id).active_member_ids_by_email(
            email for node in node_entries for email in approver_member_emails_of(node)
        )

    @staticmethod
    def _mapped_ids(node: dict, ids_by_email: dict[str, int]) -> frozenset[int]:
        return frozenset(
            ids_by_email[email.lower()]
            for email in approver_member_emails_of(node)
            if email.lower() in ids_by_email
        )

    @staticmethod
    def _as_id_set(values: Iterable) -> frozenset:
        # A value that is not an id is kept as it is: it differs from every stored set,
        # and the save's own validation refuses it.
        ids = set()
        for value in values:
            try:
                ids.add(int(value))
            except (TypeError, ValueError):
                ids.add(value)
        return frozenset(ids)

    @staticmethod
    def _stored_approver_ids(graph: Graph, key_field: str) -> dict:
        """Return `{node key: approver ids}` for the live Human nodes of `graph`, in one query.

        A node without approvers is listed with an empty set (the join yields one null row).
        """
        ids_by_node: dict = {}
        for key, user_id in HumanApprovalNode.objects.filter(graph=graph).values_list(
            key_field, "approver_users"
        ):
            approver_ids = ids_by_node.setdefault(key, set())
            if user_id is not None:
                approver_ids.add(user_id)
        return {key: frozenset(user_ids) for key, user_ids in ids_by_node.items()}

    @classmethod
    def _stored_approver_ids_by_node_id(cls, graph: Graph) -> dict[int, frozenset[int]]:
        return cls._stored_approver_ids(graph, "pk")

    @classmethod
    def _stored_approver_ids_by_node_uuid(cls, graph: Graph) -> dict[str, frozenset[int]]:
        return {
            str(node_uuid): user_ids
            for node_uuid, user_ids in cls._stored_approver_ids(graph, "uuid").items()
        }


approver_change_access = ApproverChangeAccess()
