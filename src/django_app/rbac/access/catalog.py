"""Static taxonomy for the permission matrix UI.

Single source of truth for which actions apply to which resource type. The
seeder validates `builtin_roles.json` against `applicable_actions`, so
removing an action here while that file still grants it makes the container
fail to start.
"""

from functools import reduce
from operator import or_

from django.conf import settings

from rbac.access.bitmask import bitmask_to_actions
from rbac.access.entity_permissions.registry import kinds_of
from rbac.models.enums import Permission, ResourceType

# Action metadata: ordered as the FE renders the matrix columns. View leads —
# it is the permission every other one builds on, not bit order.
ACTION_METADATA = [
    {"code": "read", "label": "View", "bit": int(Permission.READ)},
    {"code": "create", "label": "Create", "bit": int(Permission.CREATE)},
    {"code": "update", "label": "Edit", "bit": int(Permission.UPDATE)},
    {"code": "delete", "label": "Delete", "bit": int(Permission.DELETE)},
    {"code": "export", "label": "Export", "bit": int(Permission.EXPORT)},
    {"code": "use", "label": "Use", "bit": int(Permission.USE)},
    # TODO: Future actions:
    # {"code": "list", "label": "List", "bit": int(Permission.LIST)},
]


# Resource type metadata: ordered as the FE renders the matrix rows,
# grouped by `group` (admin | workspace | config).
RESOURCE_TYPE_METADATA = [
    {
        "code": ResourceType.ORGANIZATIONS.value,
        "label": "Organizations",
        "group": "admin",
        "description": "Rename and manage organization settings",
        # read = view the org-admin surface; update = rename/settings.
        # create (a new org) and delete (deactivate/reactivate) are platform-level.
        "applicable_actions": ["read", "update"],
        "platform_actions": ["create", "delete"],
    },
    {
        "code": ResourceType.MEMBERSHIPS.value,
        "label": "Memberships",
        "group": "admin",
        # Governs org MEMBERSHIP (add/remove/re-role members). The global user
        # ACCOUNT entity (create account, reset password, grant superadmin,
        # activate/deactivate) is a separate superadmin-only surface, not part
        # of this matrix — which is why there are no platform_actions here.
        "description": "Add, remove, and re-role members within an organization",
        "applicable_actions": ["create", "read", "update", "delete"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.ROLES.value,
        "label": "Roles",
        "group": "admin",
        "description": "Create/edit custom roles and assign to users",
        "applicable_actions": ["create", "read", "update", "delete"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.API_KEYS.value,
        "label": "API Keys",
        "group": "admin",
        "description": "Members' personal API keys — view and revoke",
        "applicable_actions": ["read", "delete"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.FLOWS.value,
        "label": "Flows",
        "group": "workspace",
        "description": "Workflow definitions and their nodes",
        "applicable_actions": ["create", "read", "update", "delete", "export", "use"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.AGENTS.value,
        "label": "Agents",
        "group": "workspace",
        "description": "AI agent configurations",
        "applicable_actions": ["create", "read", "update", "delete", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.TOOLS.value,
        "label": "Tools",
        "group": "workspace",
        "description": "Tool definitions and configurations",
        "applicable_actions": ["create", "read", "update", "delete", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.SURFACES.value,
        "label": "Surfaces",
        "group": "workspace",
        "description": "Agent tool/storage/knowledge access surfaces",
        "applicable_actions": ["create", "read", "update", "delete"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.KNOWLEDGE_SOURCES.value,
        "label": "Knowledge",
        "group": "workspace",
        "description": "RAG collections and embeddings",
        "applicable_actions": ["create", "read", "update", "delete", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.FILES.value,
        "label": "Storage (Files)",
        "group": "workspace",
        "description": "Files and folders in organization storage",
        "applicable_actions": ["create", "read", "update", "delete", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.PROJECTS.value,
        "label": "Projects",
        "group": "workspace",
        "description": "Organize AI agents and tasks",
        "applicable_actions": ["create", "read", "update", "delete", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.LLM_CONFIGS.value,
        "label": "LLM Configs",
        "group": "config",
        "description": "LLM model configurations and settings",
        "applicable_actions": ["create", "read", "update", "delete"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.SECRETS.value,
        "label": "Secrets",
        "group": "config",
        "description": (
            "Provider credentials and sensitive configuration. Edit replaces a value "
            "for everything that uses the secret"
        ),
        # update = change a secret's value in place; its name never changes. Without use
        # it still redirects every integration bound to the secret, hence the use
        # recommendation below.
        "applicable_actions": ["create", "read", "update", "delete", "use"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.AUDIT.value,
        "label": "Flow Session Audit",
        "group": "admin",
        "description": "Org-wide session execution trace: browse and export",
        "applicable_actions": ["read", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.USER_AUDIT.value,
        "label": "User Actions Audit",
        "group": "admin",
        "description": "Org-wide log of who changed what: browse and export",
        "applicable_actions": ["read", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.VOICE.value,
        "label": "Voice",
        "group": "config",
        "description": "Voice model configurations and settings",
        "applicable_actions": ["create", "read", "update", "delete"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.WEBHOOKS.value,
        "label": "Webhooks",
        "group": "config",
        "description": "Webhook trigger ingress routes and their auth configuration",
        "applicable_actions": ["create", "read", "update", "delete"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.KEY_VALUE_TABLES.value,
        "label": "Key-Value Tables",
        "group": "workspace",
        "description": "Key-value tables that flows read and write across runs",
        "applicable_actions": ["create", "read", "update", "delete"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.VENVS.value,
        "label": "Venvs",
        "group": "workspace",
        "description": "Python virtual environments that back code nodes and python tools",
        "applicable_actions": ["create", "read", "update", "delete", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.CUSTOM_LIBRARIES.value,
        "label": "Custom Libraries",
        "group": "workspace",
        "description": "Private Python packages the organization uploads for its venvs to install",
        "applicable_actions": ["create", "read", "update", "delete", "export"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.CHATS.value,
        "label": "Conversations",
        "group": "workspace",
        "description": "Flows exposed as chats, their conversations and the operator inbox",
        # read: inbox and bindings. use: support work (claim, release, reply, test
        # conversation). create/update/delete: bindings. Enforced by the chat service
        # through the effective-permissions endpoint, not by any Django view.
        "applicable_actions": ["create", "read", "update", "delete", "use"],
        "platform_actions": [],
    },
    {
        "code": ResourceType.DASHBOARD.value,
        "label": "Dashboard",
        "group": "admin",
        "description": "Organization statistics: sessions, token usage and resource totals",
        "applicable_actions": ["read"],
        "platform_actions": [],
    },
]


# Permissions worth granting alongside another, keyed by the permission that
# triggers the suggestion. Advisory only — nothing here is enforced; the matrix
# UI uses it to nudge the author toward a coherent role.
#
# Reading a resource pulls in whatever that resource references. Creating or
# editing one needs at least the context reading it needs (enforced by test).
# Deleting and exporting need only the resource itself.
RECOMMENDED_WITH: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {
    ResourceType.ORGANIZATIONS.value: {
        "read": (("memberships", "read"), ("roles", "read")),
        "update": (
            ("organizations", "read"),
            ("memberships", "read"),
            ("roles", "read"),
        ),
    },
    ResourceType.MEMBERSHIPS.value: {
        "create": (("memberships", "read"), ("roles", "read")),
        "update": (("memberships", "read"), ("roles", "read")),
        "delete": (("memberships", "read"),),
    },
    ResourceType.ROLES.value: {
        "create": (("roles", "read"),),
        "update": (("roles", "read"),),
        "delete": (("roles", "read"),),
    },
    ResourceType.API_KEYS.value: {
        "delete": (("api_keys", "read"),),
    },
    ResourceType.FLOWS.value: {
        "read": (("projects", "read"), ("llm_configs", "read")),
        "create": (("flows", "read"), ("projects", "read"), ("llm_configs", "read")),
        "update": (("flows", "read"), ("projects", "read"), ("llm_configs", "read")),
        "delete": (("flows", "read"),),
        "export": (("flows", "read"),),
        "use": (("flows", "read"),),
    },
    ResourceType.AGENTS.value: {
        "read": (("surfaces", "read"), ("llm_configs", "read")),
        "create": (
            ("agents", "read"),
            ("surfaces", "read"),
            ("llm_configs", "read"),
        ),
        "update": (
            ("agents", "read"),
            ("surfaces", "read"),
            ("llm_configs", "read"),
            ("voice", "read"),
        ),
        "delete": (("agents", "read"),),
        "export": (("agents", "read"),),
    },
    ResourceType.TOOLS.value: {
        "create": (("tools", "read"),),
        "update": (("tools", "read"),),
        "delete": (("tools", "read"),),
    },
    ResourceType.SURFACES.value: {
        "read": (
            ("tools", "read"),
            ("files", "read"),
            ("knowledge_sources", "read"),
        ),
        "create": (
            ("surfaces", "read"),
            ("tools", "read"),
            ("files", "read"),
            ("knowledge_sources", "read"),
        ),
        "update": (
            ("surfaces", "read"),
            ("tools", "read"),
            ("files", "read"),
            ("knowledge_sources", "read"),
        ),
        "delete": (("surfaces", "read"),),
    },
    ResourceType.KNOWLEDGE_SOURCES.value: {
        "create": (
            ("knowledge_sources", "read"),
            ("knowledge_sources", "update"),
            ("llm_configs", "read"),
        ),
        "update": (("knowledge_sources", "read"), ("llm_configs", "read")),
        "delete": (("knowledge_sources", "read"),),
        "export": (("knowledge_sources", "read"),),
    },
    ResourceType.FILES.value: {
        "create": (("files", "read"),),
        "update": (("files", "read"),),
        "delete": (("files", "read"),),
        "export": (("files", "read"),),
    },
    ResourceType.PROJECTS.value: {
        "create": (("projects", "read"), ("flows", "create"), ("flows", "update")),
        "update": (("projects", "read"), ("flows", "create"), ("flows", "update")),
        "delete": (("projects", "read"),),
        "export": (("projects", "read"),),
    },
    ResourceType.LLM_CONFIGS.value: {
        "create": (("llm_configs", "read"),),
        "update": (("llm_configs", "read"),),
        "delete": (("llm_configs", "read"),),
    },
    ResourceType.SECRETS.value: {
        "create": (("secrets", "read"),),
        "update": (("secrets", "read"), ("secrets", "use")),
        "delete": (("secrets", "read"),),
    },
    ResourceType.VOICE.value: {
        "read": (("agents", "read"),),
        "create": (("voice", "read"), ("agents", "read")),
        "update": (("voice", "read"), ("agents", "read")),
        "delete": (("voice", "read"),),
    },
    ResourceType.WEBHOOKS.value: {
        "create": (("webhooks", "read"),),
        "update": (("webhooks", "read"),),
        "delete": (("webhooks", "read"),),
    },
    ResourceType.KEY_VALUE_TABLES.value: {
        "create": (("key_value_tables", "read"),),
        "update": (("key_value_tables", "read"),),
        "delete": (("key_value_tables", "read"),),
    },
    ResourceType.VENVS.value: {
        "create": (("venvs", "read"), ("custom_libraries", "read")),
        "update": (("venvs", "read"), ("custom_libraries", "read")),
        "delete": (("venvs", "read"),),
        # The export carries the custom libraries the venv installs, and is refused
        # without read on them.
        "export": (("venvs", "read"), ("custom_libraries", "read")),
    },
    ResourceType.CUSTOM_LIBRARIES.value: {
        "create": (("custom_libraries", "read"),),
        "update": (("custom_libraries", "read"),),
        "delete": (("custom_libraries", "read"),),
        "export": (("custom_libraries", "read"),),
    },
    ResourceType.CHATS.value: {
        # No flows:read for read: the inbox shows a run's id as text without it.
        "use": (("chats", "read"),),
        # flows:read, not flows:use, by design: binding a flow to a desk is a publishing
        # decision. See `_check` in src/chat/application/orchestrators/bindings.py.
        "create": (("chats", "read"), ("flows", "read")),
        "update": (("chats", "read"), ("flows", "read")),
        "delete": (("chats", "read"),),
    },
}


_ACTION_BIT_BY_CODE = {entry["code"]: entry["bit"] for entry in ACTION_METADATA}

# The bits a role can actually be granted, **per resource**. Grantability is a
# per-resource property -- `use` is an action of `secrets`, `flows` and `chats` only --
# so a global union over ACTION_METADATA is the wrong granularity: enabling an
# action for one resource would admit its bit on every other resource, where it
# is neither applicable nor enforced. A code that is not a rendered action
# (`list`, today) contributes nothing.
_GRANTABLE_BITS_BY_RESOURCE = {
    entry["code"]: reduce(
        or_,
        (_ACTION_BIT_BY_CODE.get(code, 0) for code in entry["applicable_actions"]),
        0,
    )
    for entry in RESOURCE_TYPE_METADATA
}


def grantable_bits_for(resource_type: str) -> int:
    """Bitmask of the actions that can be granted on `resource_type`.

    The escalation ceiling compares through this so that a bit stored in the
    database which is not an action of that resource -- and therefore grants
    nothing and is enforced nowhere -- cannot refuse a legitimate grant. An
    unknown resource type yields 0.
    """
    return _GRANTABLE_BITS_BY_RESOURCE.get(resource_type, 0)


_METADATA_BY_CODE = {entry["code"]: entry for entry in RESOURCE_TYPE_METADATA}


def applicable_actions_for(resource_type: str) -> list[str]:
    """Return the applicable action codes for a resource_type, or []
    if the code is unknown. Used by the bitmask serialization helper
    to filter out non-applicable bits when rendering role responses."""
    entry = _METADATA_BY_CODE.get(resource_type)
    return entry["applicable_actions"] if entry else []


def platform_actions_for(resource_type: str) -> list[str]:
    """Return the platform (global, superadmin-only) action codes for a
    resource_type, or [] if the code is unknown. These actions are shown in
    the catalog but are never grantable into a custom role — role validation
    rejects them."""
    entry = _METADATA_BY_CODE.get(resource_type)
    return entry.get("platform_actions", []) if entry else []


def recommended_with_for(resource_type: str) -> dict[str, list[dict]]:
    """Wire-shaped recommendations for a resource_type, keyed by action.

    Every applicable action is a key — empty list when nothing is recommended —
    so a client can index without nil-checks, matching the contract the rest of
    the catalog offers. Unknown resource types yield {}."""
    entry = _METADATA_BY_CODE.get(resource_type)
    if entry is None:
        return {}
    by_action = RECOMMENDED_WITH.get(resource_type, {})
    return {
        action: [
            {"resource_type": target, "action": target_action}
            for target, target_action in by_action.get(action, ())
        ]
        for action in entry["applicable_actions"]
    }


def _entity_actions_for(entry: dict) -> list[str]:
    """Action codes a role may hold on a single item of the resource type.

    Empty for a type without per-item rules. The kinds of one type (python and MCP
    tools) are drawn as one row, so their actions are merged."""
    mask = reduce(or_, (int(kind.entity_actions) for kind in kinds_of(entry["code"])), 0)
    return bitmask_to_actions(mask, applicable=entry["applicable_actions"])


def build_catalog() -> dict:
    """The full `GET /api/permissions/catalog/` payload.

    Composes recommendations and per-item actions into fresh per-resource dicts;
    RESOURCE_TYPE_METADATA is module-level state read elsewhere and must not be
    mutated. The `chats` row is left out while CHAT_ENABLED is false, the `dashboard`
    row while DASHBOARD_ENABLED is false and the `voice` row while REALTIME_ENABLED is
    false, so the matrix shows nothing of a turned-off feature; the seeder still
    validates built-in grants against the full metadata."""
    hidden = set()
    if not settings.CHAT_ENABLED:
        hidden.add(ResourceType.CHATS.value)
    if not settings.DASHBOARD_ENABLED:
        hidden.add(ResourceType.DASHBOARD.value)
    if not settings.REALTIME_ENABLED:
        hidden.add(ResourceType.VOICE.value)
    return {
        "actions": ACTION_METADATA,
        "resource_types": [
            {
                **entry,
                "recommended_with": recommended_with_for(entry["code"]),
                "entity_actions": _entity_actions_for(entry),
            }
            for entry in RESOURCE_TYPE_METADATA
            if entry["code"] not in hidden
        ],
    }
