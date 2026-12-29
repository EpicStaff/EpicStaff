"""Which dependency types an export may bundle for one caller.

What an import needs to create an entry is its strategy's `resource_type` (see
`EntityImportExportStrategy.created_resource_type`).
"""

from rbac.access.effective import EffectivePermissions
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType

from import_export.enums import EntityType

# Dependencies a flow or tool export bundles only when the caller may export
# their resource. Only resources with a grantable `export` bit can be listed.
EXPORT_RESOURCE_MAP: dict[EntityType, ResourceType] = {
    EntityType.AGENT_DEFINITION: ResourceType.AGENTS,
    EntityType.PYTHON_CODE_TOOL: ResourceType.TOOLS,
    EntityType.MCP_TOOL: ResourceType.TOOLS,
    # A subgraph reference is gated like any other dependency (uniform rule); the
    # flow endpoints already require flows EXPORT, so the endpoints never deny it.
    EntityType.GRAPH: ResourceType.FLOWS,
    EntityType.SOURCE_COLLECTION: ResourceType.KNOWLEDGE_SOURCES,
}

# Every other type with a `resource_type` is always bundled: its resource has no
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


class ExportAccessPolicy:
    """Decides which dependency types an export may bundle for one caller."""

    def __init__(self, effective_permissions: EffectivePermissions):
        self._effective_permissions = effective_permissions

    @classmethod
    def for_user(cls, user, org_id: int | None) -> "ExportAccessPolicy":
        """Build the policy from `user`'s effective permissions in the organization."""
        return cls(PermissionResolver().resolve(user=user, org_id=org_id))

    def allows(self, entity_type: EntityType) -> bool:
        """Whether a dependency of this type may be bundled into an export."""
        resource = EXPORT_RESOURCE_MAP.get(entity_type)
        if resource is None:
            return True
        return self._effective_permissions.can(resource, Permission.EXPORT)

    def can_read(self, resource: ResourceType) -> bool:
        """Whether the caller may read `resource` in the organization."""
        return self._effective_permissions.can(resource, Permission.READ)

    def can_reveal_names(self, entity_type: EntityType) -> bool:
        """Whether the caller may see the names of excluded entities of this type."""
        resource = EXPORT_RESOURCE_MAP.get(entity_type)
        if resource is None:
            return True
        return self._effective_permissions.can(resource, Permission.READ)
