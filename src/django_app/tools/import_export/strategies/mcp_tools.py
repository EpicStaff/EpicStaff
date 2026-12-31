from typing import Literal

from django.db.models import Q
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.preparation import lookup_entry_errors
from import_export.utils import compared_values, create_filters, import_values
from rbac.authorship import resolve_author
from rbac.models.enums import ResourceType
from tables.import_export.linked_secrets import LinkedSecretsStrategy
from tables.import_export.utils import attach_labels
from tables.models import Label
from utils.naming import ensure_unique_identifier, filter_by_name_or_renamed_copy

from tools.import_export.serializers.mcp_tools import McpToolImportSerializer
from tools.models import McpTool

# Scalar fields compared for reuse, next to the rename-aware name match. An
# explicit allowlist, not every exported key: legacy files carry
# created_at/updated_at (and the source org), which a re-created tool never
# matches.
COMPARED_FIELDS = ("transport", "tool_name", "timeout", "init_timeout")


class McpToolStrategy(LinkedSecretsStrategy):
    entity_type = EntityType.MCP_TOOL
    linked_secret_fields = ("auth_secret",)
    owner_name_field = "name"
    resource_type = ResourceType.TOOLS
    serializer_class = McpToolImportSerializer

    def get_instance(self, entity_id: int):
        return McpTool.objects.filter(id=entity_id).first()

    def shape_errors(
        self,
        export_data: dict,
        *,
        stage: Literal["before_conversion", "after_conversion"],
    ) -> list[str]:
        """After conversion: the secret's name and the values the reuse lookup compares."""
        errors = super().shape_errors(export_data, stage=stage)
        if stage != "after_conversion":
            return errors
        return errors + [
            error
            for entry in export_data.get(self.entity_type, [])
            for error in lookup_entry_errors(
                self.entity_type, entry, self.serializer_class, ("name", *COMPARED_FIELDS)
            )
        ]

    def get_preview_data(self, instance: McpTool) -> dict:
        return {"id": instance.id, "name": instance.name}

    def extract_dependencies_from_instance(self, instance):
        return {EntityType.LABEL: list(instance.labels.values_list("id", flat=True))}

    def extract_org_scoped_dependencies(
        self, instance: McpTool, org_id: int
    ) -> dict[str, list[int]]:
        return {
            EntityType.LABEL: list(
                instance.labels.filter(org_id=org_id).values_list("id", flat=True)
            )
        }

    def export_entity(self, instance: McpTool) -> dict:
        data = {**self.serializer_class(instance).data, **self.exported_secret_names(instance)}
        data["labels"] = list(instance.labels.values_list("id", flat=True))
        return data

    def export_entity_org_scoped(self, instance: McpTool, org_id: int) -> dict:
        data = {**self.serializer_class(instance).data, **self.exported_secret_names(instance)}
        data["labels"] = list(instance.labels.filter(org_id=org_id).values_list("id", flat=True))
        return data

    def get_org_scope_q(self, org_id: int) -> Q:
        if org_id is None:
            return Q()
        return Q(org_id=org_id)

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> McpTool:
        org_id = kwargs.get("org_id")
        import_labels = kwargs.get("import_labels", True)
        labels_data = data.pop("labels", [])
        linked_secrets = self.linked_secrets(data, id_mapper)
        if "name" in data:
            existing_names = McpTool.objects.filter(org_id=org_id).values_list("name", flat=True)
            data["name"] = ensure_unique_identifier(
                base_name=data["name"],
                existing_names=existing_names,
                max_length=McpTool._meta.get_field("name").max_length,
            )

        serializer = self.serializer_class(data={**data, "org": org_id})
        serializer.is_valid(raise_exception=True)
        mcp_tool = serializer.save(created_by=resolve_author(kwargs.get("user")), **linked_secrets)

        if import_labels and labels_data:
            attach_labels(mcp_tool, id_mapper, labels_data, Label.Scope.TOOL)

        return mcp_tool

    def find_existing(self, data: dict, id_mapper: IDMapper, org_id: int | None = None) -> McpTool:
        # Every compared value is a stored column, so SQL decides and at most one
        # row is loaded.
        filters, null_filters = create_filters(
            compared_values(McpTool, self.serializer_class, data, COMPARED_FIELDS),
            COMPARED_FIELDS,
        )
        return filter_by_name_or_renamed_copy(
            id_mapper._reusable(
                McpTool.objects.filter(**filters, **null_filters).filter(
                    self.get_org_scope_q(org_id)
                )
            ),
            import_values(self.serializer_class, data, ("name",)).get("name"),
        ).first()
