"""Who may change the approvers of Human approval nodes: the gate around them.

Approvers decide how a flow runs, so every write that adds or changes a node's approver
set needs USE on flows as well as the write's own permission; picking them means seeing
the org's members, so it also needs READ on memberships. A new node with approvers
counts as a change; the same set in another order does not; deleting a node does not.
Every path that writes approvers (bulk save, flow import and import over an existing
flow, paste, version restore, flow from a version, flow copy, recycle-bin restore)
calls one `assert_*` method of `ApproverChangeAccess` before it writes anything.
"""

from collections.abc import Iterable

from django.db.models import Model
from rbac.access.effective import EffectivePermissions
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType
from tables.exceptions import (
    ApproversNeedMemberViewPermissionError,
    ApproversNeedRunPermissionError,
)
from tables.import_export.enums import EntityType
from tables.import_export.serializers.human_approval_node import (
    APPROVER_MEMBER_EMAILS_FIELD,
    approver_member_emails_of,
)
from tables.models import Graph, HumanApprovalNode
from tables.services.approvals.approver_directory import OrgApproverDirectory

HUMAN_APPROVAL_NODE_TYPE = EntityType.HUMAN_APPROVAL_NODE.value


class ApproverChangeAccess:
    """The flows:USE and memberships:READ gate for approver changes.

    The resolver decides, superadmin included.
    """

    def __init__(self, resolver: PermissionResolver | None = None):
        self._resolver = resolver or PermissionResolver()

    def assert_may_save(self, user, graph: Graph, human_node_payloads: list[dict]) -> None:
        """Assert `user` may write these bulk-save Human node items into `graph`.

        An item with an `id` of a node of `graph` is compared with the stored set; any
        other item is a new node. One query for the stored sets, and the resolver only
        when something changed.

        Raises:
            ApproversNeedRunPermissionError (403): an approver set changes and the role
                lacks USE on flows.
            ApproversNeedMemberViewPermissionError (403): an approver set changes and the
                role has USE on flows but lacks READ on memberships.
        """
        if not human_node_payloads:
            return
        stored = self._stored_approver_ids_by_node_id(graph)
        for item in human_node_payloads:
            incoming = self._as_id_set(item.get("approver_user_ids") or [])
            if incoming != stored.get(item.get("id"), frozenset()):
                self.assert_user_may_change(user, graph.org_id)
                return

    def assert_may_import(
        self, effective_permissions: EffectivePermissions, export_data: dict
    ) -> None:
        """Assert the caller may import a full export file.

        Covers a new flow and an import over an existing one alike. Any Human node entry
        that lists an approver email counts, member of the org or not: comparing the file
        with the org's members would let a refused caller learn who is a member from
        whether the import is refused.
        """
        if self._export_lists_any_approver(export_data):
            self.assert_may_change(effective_permissions)

    def assert_user_may_import(self, user, export_data: dict, org_id: int) -> None:
        """Resolve `user` in `org_id` only when needed, then apply `assert_may_import` (import jobs)."""
        if self._export_lists_any_approver(export_data):
            self.assert_user_may_change(user, org_id)

    def assert_may_paste(
        self, effective_permissions: EffectivePermissions, node_entries: list[dict]
    ) -> None:
        """Assert the caller may paste these exported node entries (a partial import).

        Any Human node entry that lists an approver email counts, as in `assert_may_import`.
        """
        if self._lists_any_approver(node_entries):
            self.assert_may_change(effective_permissions)

    def assert_user_may_create_from_snapshot(self, user, snapshot: dict, org_id: int) -> None:
        """Assert `user` may create a new flow of `org_id` from a version snapshot.

        Counts only approvers who are active members of `org_id`: the caller cannot write
        the snapshot, so its emails tell them nothing about the org's members.
        """
        snapshot_nodes = self._human_node_entries(snapshot.get("nodes", []))
        if snapshot_nodes and self._member_ids_by_email(snapshot_nodes, org_id):
            self.assert_user_may_change(user, org_id)

    def assert_user_may_restore_snapshot(self, user, graph: Graph, snapshot: dict) -> None:
        """Assert `user` may restore `snapshot` onto `graph`, compared per node.

        A restore keeps the version's node uuids, so a snapshot node is compared with the
        live node of the same uuid; one with no live match is a new node.
        """
        snapshot_nodes = self._human_node_entries(snapshot.get("nodes", []))
        if not snapshot_nodes:
            return
        ids_by_email = self._member_ids_by_email(snapshot_nodes, graph.org_id)
        live = self._stored_approver_ids_by_node_uuid(graph)
        for node in snapshot_nodes:
            restored = self._mapped_ids(node, ids_by_email)
            if restored != live.get(str(node.get("uuid")), frozenset()):
                self.assert_user_may_change(user, graph.org_id)
                return

    def assert_user_may_copy(self, user, graph: Graph) -> None:
        """Assert `user` may copy `graph`; the copy keeps every node's approvers."""
        if HumanApprovalNode.objects.filter(graph=graph, approver_users__isnull=False).exists():
            self.assert_user_may_change(user, graph.org_id)

    def assert_user_may_restore(self, user, org_id: int, root: Model) -> None:
        """Assert `user` may restore the recycle-bin `root`; its batch brings its nodes back."""
        batch = root.soft_delete_batch
        # A null batch would match every row binned before batches existed.
        if (
            batch is not None
            and HumanApprovalNode.all_objects.filter(
                soft_delete_batch=batch, active=False, approver_users__isnull=False
            ).exists()
        ):
            self.assert_user_may_change(user, org_id)

    def assert_may_change(self, effective_permissions: EffectivePermissions) -> None:
        """Assert the role has USE on flows, then READ on memberships.

        Raises:
            ApproversNeedRunPermissionError (403): no USE on flows; wins when both are missing.
            ApproversNeedMemberViewPermissionError (403): no READ on memberships.
        """
        if not effective_permissions.can(ResourceType.FLOWS, Permission.USE):
            raise ApproversNeedRunPermissionError()
        if not effective_permissions.can(ResourceType.MEMBERSHIPS, Permission.READ):
            raise ApproversNeedMemberViewPermissionError()

    def assert_user_may_change(self, user, org_id: int) -> None:
        """Resolve `user` in `org_id`, then apply `assert_may_change`."""
        self.assert_may_change(self._resolver.resolve(user=user, org_id=org_id))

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
