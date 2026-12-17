import type { EntityKind } from './roles.model';

export enum ActionCode {
    Create = 'create',
    Read = 'read',
    Update = 'update',
    Delete = 'delete',
    Export = 'export',
    Use = 'use', // secrets, flows (running, trigger nodes), and chat operator actions (claim, release, reply, test conversation)
    List = 'list', // unused for now
}

export enum ResourceCode {
    Organizations = 'organizations',
    Memberships = 'memberships',
    Roles = 'roles',
    Flows = 'flows',
    Agents = 'agents',
    Tools = 'tools',
    Surfaces = 'surfaces',
    KnowledgeSources = 'knowledge_sources',
    Files = 'files',
    LlmConfigs = 'llm_configs',
    ApiKeys = 'api_keys',
    Secrets = 'secrets',
    Audit = 'audit',
    UserAudit = 'user_audit',
    Voice = 'voice',
    Webhooks = 'webhooks',
    KeyValueTables = 'key_value_tables',
    Venvs = 'venvs',
    Chats = 'chats',
    CustomLibraries = 'custom_libraries',
    Dashboard = 'dashboard',
}

export interface ActivePermissions {
    org_id: number;
    is_superadmin: boolean;
    role: { id: number; name: string } | null;
    permissions: '*' | Record<ResourceCode, ActionCode[]>;
}

export interface CatalogAction {
    code: ActionCode;
    label: string;
    bit: number;
}

export interface RecommendedPermission {
    resource_type: ResourceCode;
    action: ActionCode;
}

export interface CatalogResourceType {
    code: ResourceCode;
    label: string;
    group: string;
    description: string;
    applicable_actions: ActionCode[];
    /** Global, superadmin-only actions that are never grantable via a role.
     *  For `organizations`: `['create','delete']`; empty (`[]`) for everything else. */
    platform_actions: ActionCode[];
    recommended_with: Record<ActionCode, RecommendedPermission[]>;
    /** The actions a role may hold on a single item of the type (empty for a type without per-item rules).
     *  For files it omits Create, which a folder rule may hold too. */
    entity_actions: ActionCode[];
}

export interface CatalogResponse {
    actions: CatalogAction[];
    resource_types: CatalogResourceType[];
}

export interface OrgCapability {
    org: { id: number; name: string };
    /** `null` when the membership has no role assigned. */
    role: { id: number; name: string } | null;
    permissions: Record<ResourceCode, ActionCode[]>;
}

/** Response from `GET /api/permissions/me/orgs/`.
 *  - Superadmin (JWT session, as this app calls it): `{ is_superadmin: true, permissions: '*' }` (no `orgs`).
 *  - Regular user: `{ is_superadmin: false, orgs: [...] }` (no `permissions`).
 *  - USER API key caller (not this app): `orgs` with the key's org only, even for a superadmin
 *    (`is_superadmin: true`, no `permissions`). */
export interface MyOrgPermissionsResponse {
    is_superadmin: boolean;
    orgs?: OrgCapability[];
    permissions?: '*';
}

/** An item named in a 403 refusal. `id` is null for an item the caller cannot open. */
export interface DeniedEntity {
    entity_type: EntityKind;
    id: number | null;
    name: string;
    action: ActionCode;
}

/** `context` of the error a 403 that names the items it refused carries (`entity_permission_denied`,
 *  `permission_escalation_denied`, `trigger_nodes_require_use_permission`). The sentence to show is the error's
 *  `detail`. */
export interface DeniedEntitiesErrorContext {
    denied_entities: DeniedEntity[];
    /** Whether refused items the caller cannot see are among them: never named, never counted. */
    has_hidden_denied_entities: boolean;
    /** Refused items the caller can see but `denied_entities` does not name (it names at most 20). */
    more_denied_count: number;
}

/** An action a machine (a surface, a flow node) may take on a file or folder, as the file access lists name it. */
export type FileAccessAction = 'list' | 'view' | 'edit' | 'delete';

/** How a file the reader can't see is named where no name of it is known (a file access row, a node's pick). */
export const HIDDEN_FILE_NAME = 'Hidden file';

/** A warning on a copy: the copy lost access to a file the source could reach. `path` is "" for a purged file. */
export interface FileAccessDroppedWarning {
    type: 'file_access_dropped';
    path: string;
    actions: FileAccessAction[];
    source: string;
    message: string;
}
