from agents.models import Surface, SurfaceKnowledge, SurfaceMcpTool, SurfacePythonTool
from django.db.models import Q
from rbac.authorship import resolve_author

from tables.import_export.constants import MAX_REUSE_CANDIDATES
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.serializers.inline_surface import (
    create_python_tool_connections,
    python_tool_connection_key,
    remap_python_tool_connections,
)
from tables.import_export.serializers.surface import SurfaceImportSerializer
from tables.import_export.serializers.surface_knowledge import (
    KNOWLEDGE_PREFETCH,
    create_knowledge,
    knowledge_key_of_entries,
    knowledge_key_of_rows,
)
from tables.import_export.strategies.base import EntityImportExportStrategy
from tables.import_export.strategies.nodes.inline_surface_helpers import surface_reference_ids
from tables.import_export.utils import (
    attach_labels,
    compared_values,
    ensure_unique_identifier,
    filter_by_name_or_renamed_copy,
    import_values,
    resolve_import_organization,
)
from tables.models.label_models import Label


class SurfaceStrategy(EntityImportExportStrategy):
    entity_type = EntityType.SURFACE
    serializer_class = SurfaceImportSerializer

    def get_instance(self, entity_id: int) -> Surface:
        return Surface.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance: Surface) -> dict:
        return {"id": instance.id, "name": instance.name}

    def extract_dependencies_from_instance(self, instance: Surface) -> dict:
        deps = {}

        deps[EntityType.PYTHON_CODE_TOOL] = list(
            instance.python_tools.values_list("python_tool_id", flat=True)
        )
        deps[EntityType.MCP_TOOL] = list(instance.mcp_tools.values_list("mcp_tool_id", flat=True))
        deps[EntityType.SOURCE_COLLECTION] = list(
            instance.knowledge.values_list("collection_id", flat=True)
        )
        deps[EntityType.LABEL] = list(instance.labels.values_list("id", flat=True))

        return deps

    def export_entity(self, instance: Surface) -> dict:
        data = self.serializer_class(instance).data
        data["labels"] = list(instance.labels.values_list("id", flat=True))
        return data

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> Surface:
        tools = data.pop("tools", {})
        knowledge = data.pop("knowledge", [])
        data.pop("owner_agent", None)
        labels_data = data.pop("labels", [])
        data.pop("id", None)

        organization = resolve_import_organization(kwargs.get("org_id"))

        if "name" in data:
            existing_names = Surface.objects.filter(org=organization).values_list("name", flat=True)
            data["name"] = ensure_unique_identifier(
                base_name=data["name"],
                existing_names=existing_names,
            )

        id_mapper._note_references(
            surface_reference_ids(
                {"tools": tools, "knowledge": knowledge}, id_mapper, kwargs.get("org_id")
            ),
        )
        serializer = self.serializer_class(data=data)
        serializer.is_valid(raise_exception=True)
        surface = serializer.save(
            org=organization,
            owner_agent=kwargs.get("owner_agent"),
            created_by=resolve_author(kwargs.get("user")),
        )

        create_python_tool_connections(
            SurfacePythonTool,
            {"surface": surface},
            remap_python_tool_connections(tools.get(EntityType.PYTHON_CODE_TOOL, []), id_mapper),
            user=kwargs.get("user"),
            org_id=kwargs.get("org_id"),
        )
        self._create_mcp_tools(surface, tools, id_mapper)
        create_knowledge(
            SurfaceKnowledge, {"surface": surface}, knowledge, id_mapper, kwargs.get("org_id")
        )
        # Only shared surfaces carry labels; an owned entry's are left off.
        if kwargs.get("import_labels", True) and labels_data and surface.owner_agent_id is None:
            attach_labels(surface, id_mapper, labels_data, Label.Scope.SURFACE)

        return surface

    def _find_reusable(self, data: dict, id_mapper: IDMapper, org_id: int | None) -> Surface | None:
        """Reuse a matching surface only if the importer holds all of its file access rows.

        Every surface an import maps onto, for a node's `surface_list` or an agent's
        default surfaces, comes through here. Its rows are not in the file, so another
        surface with the same content would hand the importer's flow or agent file
        actions the importer lacks; the entry then gets a new surface without rows.
        """
        existing = super()._find_reusable(data, id_mapper, org_id)
        if existing is None or not id_mapper._holds_file_access_of([existing]):
            return None
        return existing

    def find_existing(self, data: dict, id_mapper: IDMapper, org_id: int | None = None) -> Surface:
        # Entries that reach this method are shared: nest_owned_surface_entries
        # hands owned ones to AgentDefinitionStrategy. A shared entry reuses only
        # a shared row -- an agent's owned surface may not be listed by another
        # agent or node, and would be deleted together with its owner. SQL
        # narrows on stored columns; the tool sets are compared in Python.
        content_key = self.entry_content_key(data, id_mapper, org_id)
        candidates = filter_by_name_or_renamed_copy(
            Surface.objects.filter(
                self.get_org_scope_q(org_id),
                owner_agent__isnull=True,
                instructions=content_key[0],
            ).prefetch_related("python_tools", "mcp_tools", *KNOWLEDGE_PREFETCH),
            import_values(self.serializer_class, data, ("name",)).get("name"),
        )[:MAX_REUSE_CANDIDATES]
        return next(
            (
                candidate
                for candidate in candidates
                if self.surface_content_key(candidate) == content_key
            ),
            None,
        )

    def entry_content_key(
        self, data: dict, id_mapper: IDMapper, org_id: int | None = None
    ) -> tuple:
        """Return the content an exported surface entry is matched on.

        Instructions as the import serializer stores them (the model default
        when missing) plus the remapped python tool connections, the MCP tool set
        with modes and the knowledge entries whose collection resolves in `org_id`;
        equal to `surface_content_key` of an equivalent stored surface.
        """
        tools = data.get("tools", {})
        python_tool_connections = {
            python_tool_connection_key(connection)
            for connection in remap_python_tool_connections(
                tools.get(EntityType.PYTHON_CODE_TOOL, []), id_mapper
            )
        }
        mcp_tool_pairs = self._remap_tool_set(
            tools.get(EntityType.MCP_TOOL, []),
            "mcp_tool_id",
            EntityType.MCP_TOOL,
            id_mapper,
        )
        instructions = compared_values(Surface, self.serializer_class, data, ("instructions",))
        return (
            instructions["instructions"],
            frozenset(python_tool_connections),
            frozenset(mcp_tool_pairs),
            knowledge_key_of_entries(data.get("knowledge", []), id_mapper, org_id),
        )

    @staticmethod
    def surface_content_key(surface: Surface) -> tuple:
        """Return `entry_content_key` for a stored surface (tools and knowledge prefetched)."""
        return (
            surface.instructions,
            frozenset(python_tool_connection_key(row) for row in surface.python_tools.all()),
            frozenset((row.mcp_tool_id, row.mode) for row in surface.mcp_tools.all()),
            knowledge_key_of_rows(surface.knowledge.all()),
        )

    def get_org_scope_q(self, org_id: int) -> Q:
        organization = resolve_import_organization(org_id)
        if organization is None:
            return Q()
        return Q(org=organization)

    def _remap_tool_set(
        self, entries: list, id_field: str, entity_type: EntityType, id_mapper: IDMapper
    ) -> set:
        remapped = set()

        for entry in entries:
            new_id = id_mapper.get_or_none(entity_type, entry[id_field])
            if new_id is None:
                continue

            remapped.add((new_id, entry["mode"]))

        return remapped

    def _create_mcp_tools(self, surface: Surface, tools: dict, id_mapper: IDMapper):
        mcp_tool_rows = []

        for entry in tools.get(EntityType.MCP_TOOL, []):
            new_id = id_mapper.get_or_none(EntityType.MCP_TOOL, entry["mcp_tool_id"])
            if new_id is None:
                continue

            mcp_tool_rows.append(
                SurfaceMcpTool(
                    surface=surface,
                    mcp_tool_id=new_id,
                    mode=entry["mode"],
                )
            )

        SurfaceMcpTool.objects.bulk_create(mcp_tool_rows, ignore_conflicts=True)
