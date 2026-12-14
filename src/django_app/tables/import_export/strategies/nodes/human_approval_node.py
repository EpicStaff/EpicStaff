from rbac.authorship import resolve_author

from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.serializers.human_approval_node import (
    APPROVER_MEMBER_EMAILS_FIELD,
    HumanApprovalNodeImportSerializer,
    approver_member_emails_of,
)
from tables.import_export.strategies.base import EntityImportExportStrategy
from tables.models import HumanApprovalNode
from tables.services.approvals.approver_directory import OrgApproverDirectory


class HumanApprovalNodeStrategy(EntityImportExportStrategy):
    """Exports member approvers by email and maps them to the importing organization's members.

    A member approver with no active member of the same email in the flow's organization
    is dropped, and the import answer warns about it. A node left without approvers is
    still imported; the flow cannot be saved until one is added. Its routes are remapped
    by `GraphStrategy.recreate_graph_children`.
    """

    entity_type = EntityType.HUMAN_APPROVAL_NODE
    serializer_class = HumanApprovalNodeImportSerializer

    def get_instance(self, entity_id: int) -> HumanApprovalNode | None:
        return HumanApprovalNode.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance: HumanApprovalNode) -> dict:
        return {"id": instance.id, "graph": instance.graph_id}

    def extract_dependencies_from_instance(self, instance: HumanApprovalNode) -> dict:
        return {EntityType.GRAPH: [instance.graph_id]}

    def export_entity(self, instance: HumanApprovalNode) -> dict:
        return self.serializer_class(instance).data

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> HumanApprovalNode:
        graph_id = id_mapper.get_or_none(EntityType.GRAPH, data.pop("graph", None))
        member_emails = approver_member_emails_of(data)
        data.pop(APPROVER_MEMBER_EMAILS_FIELD, None)

        serializer = self.serializer_class(data={**data, "graph": graph_id})
        serializer.is_valid(raise_exception=True)
        node = serializer.save(
            created_by=resolve_author(kwargs.get("user")),
            node_number=kwargs.get("node_number"),
        )

        member_ids_by_email = OrgApproverDirectory(node.graph.org_id).active_member_ids_by_email(
            member_emails
        )
        node.approver_users.set(set(member_ids_by_email.values()))
        for email in member_emails:
            if email.lower() not in member_ids_by_email:
                id_mapper.add_warning(
                    f"Human approval node '{node.node_name}': approver {email} is not a member "
                    "of this organization and was removed."
                )
        if not member_ids_by_email:
            id_mapper.add_warning(
                f"Human approval node '{node.node_name}' has no approvers left. "
                "Add an approver before the flow can be saved."
            )
        return node
