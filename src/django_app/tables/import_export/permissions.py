"""Maps import EntityType -> RBAC ResourceType for per-resource CREATE checks.

Every importable entity type that creates a top-level row must be listed, mapped
to the same ResourceType its API ViewSet gates on; a type absent from the map is
created on import without any permission check. Unlisted on purpose: SESSION
(not importable) and graph node types (created as children of a flow, which is
gated as FLOWS), and AUDIT_FILTER_PRESET (a personal saved search over audit data;
an entry with the same search as the importer's own preset or any shared preset in
their org is reused, otherwise a private preset is created for the importer with copy
numbering; no role holds CREATE on AUDIT or USER_AUDIT, and its own import endpoint is
gated on the read right of the preset's audit domain). Tags map to their parent resource; models and provider voice
configs map to LLM_CONFIGS. The voice config types are listed here although their strategies are
registered by the `realtime` app: a type missing from this map would import unchecked.
"""

from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType

from tables.import_export.enums import EntityType
from tables.models.label_models import Label

ENTITY_RESOURCE_MAP: dict[EntityType, ResourceType] = {
    EntityType.AGENT: ResourceType.AGENTS,
    EntityType.AGENT_TAG: ResourceType.AGENTS,
    EntityType.AGENT_DEFINITION: ResourceType.AGENTS,
    EntityType.SURFACE: ResourceType.SURFACES,
    EntityType.CREW: ResourceType.PROJECTS,
    EntityType.CREW_TAG: ResourceType.PROJECTS,
    EntityType.GRAPH: ResourceType.FLOWS,
    EntityType.GRAPH_TAG: ResourceType.FLOWS,
    EntityType.WEBHOOK_TRIGGER: ResourceType.WEBHOOKS,
    EntityType.LABEL: ResourceType.FLOWS,
    EntityType.LLM_CONFIG: ResourceType.LLM_CONFIGS,
    EntityType.EMBEDDING_CONFIG: ResourceType.LLM_CONFIGS,
    EntityType.OPENAI_REALTIME_CONFIG: ResourceType.LLM_CONFIGS,
    EntityType.ELEVENLABS_REALTIME_CONFIG: ResourceType.LLM_CONFIGS,
    EntityType.GEMINI_REALTIME_CONFIG: ResourceType.LLM_CONFIGS,
    EntityType.DECISION_CONFIG: ResourceType.LLM_CONFIGS,
    EntityType.LLM_MODEL: ResourceType.LLM_CONFIGS,
    EntityType.EMBEDDING_MODEL: ResourceType.LLM_CONFIGS,
    EntityType.LLM_CONFIG_TAG: ResourceType.LLM_CONFIGS,
    EntityType.LLM_MODEL_TAG: ResourceType.LLM_CONFIGS,
    EntityType.EMBEDDING_MODEL_TAG: ResourceType.LLM_CONFIGS,
    EntityType.CUSTOM_LIBRARY: ResourceType.CUSTOM_LIBRARIES,
    EntityType.VENV: ResourceType.VENVS,
    EntityType.PYTHON_CODE_TOOL: ResourceType.TOOLS,
    EntityType.MCP_TOOL: ResourceType.TOOLS,
    EntityType.SOURCE_COLLECTION: ResourceType.KNOWLEDGE_SOURCES,
}

# A label is created under the permission of its own tree, like the label endpoints
# (labels/, tool-labels/, agent-labels/, surface-labels/). A scope the importer reads
# as a flow label (unknown or missing) falls back to the LABEL entry above.
LABEL_SCOPE_RESOURCE_MAP: dict[str, ResourceType] = {
    Label.Scope.FLOW: ResourceType.FLOWS,
    Label.Scope.TOOL: ResourceType.TOOLS,
    Label.Scope.AGENT: ResourceType.AGENTS,
    Label.Scope.SURFACE: ResourceType.SURFACES,
}


def created_resource_type(entity_type: EntityType, entity_data: dict) -> ResourceType | None:
    """The resource whose CREATE an import needs to create `entity_data` as `entity_type`."""
    if entity_type == EntityType.LABEL:
        return LABEL_SCOPE_RESOURCE_MAP.get(
            entity_data.get("scope"), ENTITY_RESOURCE_MAP[EntityType.LABEL]
        )
    return ENTITY_RESOURCE_MAP.get(entity_type)


# Dependencies a flow or tool export bundles only when the caller may export
# their resource. Only resources with a grantable `export` bit can be listed.
EXPORT_RESOURCE_MAP: dict[EntityType, ResourceType] = {
    EntityType.AGENT_DEFINITION: ResourceType.AGENTS,
    EntityType.PYTHON_CODE_TOOL: ResourceType.TOOLS,
    EntityType.MCP_TOOL: ResourceType.TOOLS,
    # A subflow is bundled only with Export on it, like any other dependency; one
    # without is left out and named in the export's exclusions.
    EntityType.GRAPH: ResourceType.FLOWS,
    EntityType.SOURCE_COLLECTION: ResourceType.KNOWLEDGE_SOURCES,
}

# Every other ENTITY_RESOURCE_MAP type is always bundled: its resource has no
# grantable `export` bit (surfaces, llm configs, webhooks), or it is a label/tag
# that only decorates the exported entity. A new type must land in one of the
# two collections; test_export_permission_entity_coverage enforces it.
EXPORT_EXEMPT_TYPES: frozenset[EntityType] = frozenset(
    {
        # The code of a flow or tool cannot run without its venv, so they travel with it
        # whatever the caller's export right on venvs; a custom library a venv installs
        # is refused for a caller who may not read it (`assert_custom_libraries_readable`).
        EntityType.VENV,
        EntityType.CUSTOM_LIBRARY,
        EntityType.AGENT,
        EntityType.AGENT_TAG,
        EntityType.SURFACE,
        EntityType.CREW,
        EntityType.CREW_TAG,
        EntityType.GRAPH_TAG,
        EntityType.WEBHOOK_TRIGGER,
        EntityType.LABEL,
        EntityType.LLM_CONFIG,
        EntityType.EMBEDDING_CONFIG,
        EntityType.OPENAI_REALTIME_CONFIG,
        EntityType.ELEVENLABS_REALTIME_CONFIG,
        EntityType.GEMINI_REALTIME_CONFIG,
        EntityType.DECISION_CONFIG,
        EntityType.LLM_MODEL,
        EntityType.EMBEDDING_MODEL,
        EntityType.LLM_CONFIG_TAG,
        EntityType.LLM_MODEL_TAG,
        EntityType.EMBEDDING_MODEL_TAG,
    }
)


# The kind of item a role may hold own rules on (`EntityPermissionKind.code`), by the
# entity type of its rows.
_ENTITY_PERMISSION_KINDS: dict[EntityType, str] = {
    EntityType.GRAPH: "flow",
    EntityType.AGENT_DEFINITION: "agent",
    EntityType.PYTHON_CODE_TOOL: "python_tool",
    EntityType.MCP_TOOL: "mcp_tool",
    EntityType.SOURCE_COLLECTION: "knowledge_source",
}


class ExportAccessPolicy:
    """Decides which dependencies an export may bundle for one caller: Export on each.

    A dependency of a type with per-item rules is asked per item, by the caller's role
    and its own rules, in the organization the export reads; one query per kind and
    action, the first time a dependency of that kind is asked about. A shared built-in
    item takes no rule: the resource type decides for it, as it does for every item
    without an organization or for a principal that takes no rules.

    Args:
        org_id: The organization the export reads; None for an export of no
            organization, decided by the resource types alone.
    """

    def __init__(self, effective_permissions: EffectivePermissions, org_id: int | None):
        self._effective_permissions = effective_permissions
        self._entity_permissions = (
            EntityPermissionResolver(effective_permissions, org_id)
            if org_id is not None and effective_permissions.has_entity_rules
            else None
        )
        self._ids_holding: dict[tuple[str, Permission], frozenset[int]] = {}

    @classmethod
    def for_user(cls, user, org_id: int | None) -> "ExportAccessPolicy":
        """Build the policy from `user`'s effective permissions in the organization."""
        return cls(PermissionResolver().resolve(user=user, org_id=org_id), org_id)

    def allows(self, entity_type: EntityType, entity_id: int) -> bool:
        """Whether this dependency may be bundled into an export."""
        return self._holds(entity_type, entity_id, Permission.EXPORT)

    def can_read(self, resource: ResourceType) -> bool:
        """Whether the caller may read `resource` in the organization."""
        return self._effective_permissions.can(resource, Permission.READ)

    def _may_view(self, entity_type: EntityType, entity_id: int) -> bool:
        """Whether the caller may view this dependency, so be told its id."""
        return self._holds(entity_type, entity_id, Permission.READ)

    def _holds(self, entity_type: EntityType, entity_id: int, action: Permission) -> bool:
        resource = EXPORT_RESOURCE_MAP.get(entity_type)
        if resource is None:
            return True
        kind_code = _ENTITY_PERMISSION_KINDS.get(entity_type)
        if self._entity_permissions is None or kind_code is None:
            return self._effective_permissions.can(resource, action)
        return entity_id in self._ids_holding_of(kind_code, action)

    def _ids_holding_of(self, kind_code: str, action: Permission) -> frozenset[int]:
        # NOTE: reads the ids of every item of the kind the caller holds `action` on,
        # once per export. Ask for the dependency ids alone if an organization ever
        # holds so many items that this read shows up.
        key = (kind_code, action)
        if key not in self._ids_holding:
            kind = kind_for(kind_code)
            ids = set(
                self._entity_permissions.accessible(kind, action).values_list("pk", flat=True)
            )
            if self._effective_permissions.can(kind.resource_type, action):
                ids |= set(
                    self._entity_permissions.with_actions(kind)
                    .filter(org__isnull=True)
                    .values_list("pk", flat=True)
                )
            self._ids_holding[key] = frozenset(ids)
        return self._ids_holding[key]
