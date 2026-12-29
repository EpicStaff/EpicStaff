"""The export jobs of the tools: one per tool type, and one for tools of several types."""

from collections.abc import Iterable

from django.db.models import Q, QuerySet
from import_export.enums import EntityType
from import_export.export_format_strategies import ArchiveExportFormatStrategy
from import_export.models import TransferJob
from import_export.permissions import ExportAccessPolicy
from import_export.registry import entity_registry
from import_export.services.export_service import ExportService
from import_export.transfer_jobs.export_definitions import (
    EnvelopeExportDefinition,
    ExportArtifact,
    ExportJobDefinition,
    export_definition,
    in_org,
    register_export_definition,
)
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import ResourceType
from tables.models.user import User

from tools.import_export.constants import TOOL_ENTITY_TYPES, TOOLS_MAIN_ENTITY
from tools.models import McpTool, PythonCodeTool


class ToolsExportDefinition(ExportJobDefinition):
    """Tools of several types in one `export.json`, which imports through `tools/import/`.

    The job's request holds the ids of each type under its `TOOL_ENTITY_TYPES` key, and
    who may export which is what the definition of that type says.
    """

    main_entity = TransferJob.MainEntity.TOOLS
    file_prefix = "tools"
    resource_type = ResourceType.TOOLS
    plural_label = "tools"

    def scoped_queryset(self, *, user: User, org_id: int) -> QuerySet:
        return _union_of_names(
            export_definition(entity_type).scoped_queryset(user=user, org_id=org_id)
            for entity_type in TOOL_ENTITY_TYPES.values()
        )

    def selected_items(self, *, user: User, org_id: int, request: dict) -> QuerySet:
        return _union_of_names(
            export_definition(entity_type).selected_items(
                user=user, org_id=org_id, request={"ids": request.get(key, [])}
            )
            for key, entity_type in TOOL_ENTITY_TYPES.items()
        )

    def item_count(self, request: dict) -> int:
        return sum(len(set(request.get(key, []))) for key in TOOL_ENTITY_TYPES)

    def _assert_may_export(
        self,
        selected: QuerySet,
        *,
        request: dict,
        entity_permissions: EntityPermissionResolver,
        not_found: Exception,
    ) -> None:
        # `selected` holds names only, so each type's own definition checks its own items.
        for key, entity_type in TOOL_ENTITY_TYPES.items():
            definition = export_definition(entity_type)
            ids = request.get(key, [])
            definition._assert_may_export(
                definition._model.objects.filter(pk__in=ids),
                request={"ids": ids},
                entity_permissions=entity_permissions,
                not_found=not_found,
            )

    def build_request(self, validated_data: dict) -> dict:
        return {
            key: list(validated_data[key]) for key in TOOL_ENTITY_TYPES if validated_data.get(key)
        }

    def item_name(self, instance) -> str:
        return instance["name"]

    def write_archive(
        self, job: TransferJob, selected: QuerySet, *, policy: ExportAccessPolicy, org_id: int
    ) -> ExportArtifact:
        result = ExportService(entity_registry).export_selection(
            {
                entity_type: job.request[key]
                for key, entity_type in TOOL_ENTITY_TYPES.items()
                if key in job.request
            },
            main_entity=TOOLS_MAIN_ENTITY,
            org_id=org_id,
            policy=policy,
        )
        return ExportArtifact(
            path=ArchiveExportFormatStrategy().render_to_file(result),
            base_name=self.base_name(selected, job.request),
            excluded=result.excluded,
        )


def _union_of_names(querysets: Iterable[QuerySet]) -> QuerySet:
    # UNION ALL: two tools may share a name, and each must be counted.
    first, *others = (queryset.order_by().values("name") for queryset in querysets)
    return first.union(*others, all=True)


def _python_tool_scope(user: User, org_id: int) -> Q:
    # Built-in tools belong to no organization and every one may export them.
    return Q(built_in=True) | Q(org_id=org_id)


def register_tools_export_definitions() -> None:
    """Register the export jobs of the tools; called from `ToolsConfig.ready()`."""
    for definition in (
        EnvelopeExportDefinition(
            entity_type=EntityType.PYTHON_CODE_TOOL,
            model=PythonCodeTool,
            file_prefix="python_code_tool",
            plural_label="tools",
            scope=_python_tool_scope,
        ),
        EnvelopeExportDefinition(
            entity_type=EntityType.MCP_TOOL,
            model=McpTool,
            file_prefix="mcp_tool",
            plural_label="MCP tools",
            scope=in_org,
        ),
        ToolsExportDefinition(),
    ):
        register_export_definition(definition.main_entity, definition)
