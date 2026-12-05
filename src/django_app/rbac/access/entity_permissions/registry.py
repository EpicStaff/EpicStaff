"""The kinds of items a role can hold its own actions on.

Adding a kind is one entry here, its rule model in `rbac/models/entity_permission.py`
and that model's migration.
"""

from collections.abc import Mapping
from types import MappingProxyType

from django.db.models import Model

from rbac.access.entity_permissions.dependencies import ActionDependencies
from rbac.access.entity_permissions.kinds import (
    EntityPermissionKind,
    FlatEntityPermissionKind,
    StorageEntityPermissionKind,
)
from rbac.models.enums import Permission, ResourceType

_VIEW_EDIT_DELETE_EXPORT = (
    Permission.READ | Permission.UPDATE | Permission.DELETE | Permission.EXPORT
)
_EVERY_ACTION_NEEDS_VIEW = ActionDependencies()
# The one kind whose items form a tree; the code that works on storage paths asks for it.
_FILE_KIND_CODE = "file"

# Kinds of one resource type stay in this order wherever they are listed together.
_KINDS: tuple[EntityPermissionKind, ...] = (
    FlatEntityPermissionKind(
        code="flow",
        resource_type=ResourceType.FLOWS,
        model_label="tables.Graph",
        rule_model_label="rbac.RoleFlowEntityPermission",
        link_field="graph",
        entity_actions=_VIEW_EDIT_DELETE_EXPORT | Permission.USE,
        # A flow is referenced as a subflow, which runs it.
        reference_action=Permission.USE,
        dependencies=_EVERY_ACTION_NEEDS_VIEW,
        supports_auto_grant=True,
    ),
    FlatEntityPermissionKind(
        code="agent",
        resource_type=ResourceType.AGENTS,
        model_label="agents.AgentDefinition",
        rule_model_label="rbac.RoleAgentEntityPermission",
        link_field="agent_definition",
        entity_actions=_VIEW_EDIT_DELETE_EXPORT,
        reference_action=Permission.READ,
        dependencies=_EVERY_ACTION_NEEDS_VIEW,
        supports_auto_grant=True,
    ),
    FlatEntityPermissionKind(
        code="python_tool",
        resource_type=ResourceType.TOOLS,
        model_label="tables.PythonCodeTool",
        rule_model_label="rbac.RolePythonToolEntityPermission",
        link_field="python_code_tool",
        entity_actions=_VIEW_EDIT_DELETE_EXPORT,
        reference_action=Permission.READ,
        dependencies=_EVERY_ACTION_NEEDS_VIEW,
        supports_auto_grant=True,
    ),
    FlatEntityPermissionKind(
        code="mcp_tool",
        resource_type=ResourceType.TOOLS,
        model_label="tables.McpTool",
        rule_model_label="rbac.RoleMcpToolEntityPermission",
        link_field="mcp_tool",
        entity_actions=_VIEW_EDIT_DELETE_EXPORT,
        reference_action=Permission.READ,
        dependencies=_EVERY_ACTION_NEEDS_VIEW,
        supports_auto_grant=True,
    ),
    FlatEntityPermissionKind(
        code="knowledge_source",
        resource_type=ResourceType.KNOWLEDGE_SOURCES,
        model_label="tables.SourceCollection",
        rule_model_label="rbac.RoleKnowledgeSourceEntityPermission",
        link_field="source_collection",
        entity_actions=_VIEW_EDIT_DELETE_EXPORT,
        reference_action=Permission.READ,
        dependencies=_EVERY_ACTION_NEEDS_VIEW,
        supports_auto_grant=True,
        name_field="collection_name",
    ),
    FlatEntityPermissionKind(
        code="secret",
        resource_type=ResourceType.SECRETS,
        model_label="tables.Secret",
        rule_model_label="rbac.RoleSecretEntityPermission",
        link_field="secret",
        # Edit changes the value in place; the name never changes.
        entity_actions=Permission.READ | Permission.UPDATE | Permission.USE | Permission.DELETE,
        reference_action=Permission.USE,
        dependencies=_EVERY_ACTION_NEEDS_VIEW,
        supports_auto_grant=True,
    ),
    StorageEntityPermissionKind(
        code=_FILE_KIND_CODE,
        resource_type=ResourceType.FILES,
        model_label="tables.StorageFile",
        rule_model_label="rbac.RoleFileEntityPermission",
        link_field="storage_file",
        entity_actions=_VIEW_EDIT_DELETE_EXPORT,
        reference_action=Permission.READ,
        # Create belongs to folder rules only: a new file or folder inherits from the
        # folder it lands in, so nothing is auto-granted either.
        dependencies=ActionDependencies(folder_exempt_actions=Permission.CREATE),
        supports_auto_grant=False,
    ),
)

ENTITY_PERMISSION_KINDS: Mapping[str, EntityPermissionKind] = MappingProxyType(
    {kind.code: kind for kind in _KINDS}
)

PER_ENTITY_RESOURCE_TYPES: frozenset[str] = frozenset(kind.resource_type.value for kind in _KINDS)


def kind_for(code: str) -> EntityPermissionKind:
    """Return the kind with this wire code.

    Raises:
        ValueError: No kind has this code; the message lists the known codes.
    """
    try:
        return ENTITY_PERMISSION_KINDS[code]
    except KeyError:
        known_codes = ", ".join(ENTITY_PERMISSION_KINDS)
        raise ValueError(
            f"Unknown entity permission kind {code!r}. Known kinds: {known_codes}."
        ) from None


def kind_for_model(model: type[Model]) -> EntityPermissionKind | None:
    """Return the kind whose items are rows of `model`, or None when it has no kind."""
    return next((kind for kind in _KINDS if kind.model is model), None)


def kinds_of(resource_type: str) -> tuple[EntityPermissionKind, ...]:
    """Return the kinds sharing a resource type; empty for a type without per-item rules."""
    return tuple(kind for kind in _KINDS if kind.resource_type == resource_type)


# NOTE: private until its public name is approved; the role permission editor and the
# role response both ask it, so they cannot disagree about which types have the setting.
def _has_auto_grant(resource_type: str) -> bool:
    """Return whether a role chooses, for this type, if its default actions apply to new items.

    True when the type has per-item rules and every kind of it supports the choice.
    """
    kinds = kinds_of(resource_type)
    return bool(kinds) and all(kind.supports_auto_grant for kind in kinds)
