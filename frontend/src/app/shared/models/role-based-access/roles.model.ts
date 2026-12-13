import { ActionCode } from './permissions.model';

export interface RolePermission {
    resource_type: string;
    actions: ActionCode[];
    /** Whether the Default Actions apply to items other roles create. Only on resource types with per-item
     *  rules; read a missing value as true. Left out of a write, the stored value stays. */
    auto_grant_new_entities?: boolean;
}

/** A kind of item a role can hold its own rule on. */
export type EntityKind = 'flow' | 'agent' | 'python_tool' | 'mcp_tool' | 'knowledge_source' | 'secret' | 'file';

/** One change of the role's own rule on one item. */
export interface EntityPermissionChange {
    entity_kind: EntityKind;
    entity_id: number;
    /** `[]` is a rule with no actions (hides the item); `null` removes the rule. */
    actions: ActionCode[] | null;
    /** Only on a folder with `actions: null`: also remove every own rule of the role inside the folder. */
    include_inside?: boolean;
}

/** Takes actions off every own rule of the role on items of one kind, items the saver can't see included. Taking
 *  View off takes every action off too, except Create on a folder. */
export interface RemoveActionsEverywhere {
    entity_kind: EntityKind;
    actions: ActionCode[];
}

/** What the top state of a kind is computed from; returned by the row list endpoints. */
export interface OwnRuleSummary {
    /** Items of the kind, viewable by the caller, whose actions differ from the Default Actions. */
    rules: number;
    /** How many of those items hold each action. An action no differing item holds may be absent. */
    rules_with_action: Partial<Record<ActionCode, number>>;
    /** How many of those items can hold each action and do not (a file cannot hold `create`, so it is in neither map). */
    rules_without_action: Partial<Record<ActionCode, number>>;
    /** Whether any item of the kind (files: any top-level item) has no rule. */
    has_items_without_rule: boolean;
}

/** Gives actions to every item of one kind, items the saver can't see included. */
export interface GiveActionsEverywhere {
    entity_kind: EntityKind;
    actions: ActionCode[];
}

export interface GetRoleResponse {
    id: number;
    name: string;
    description: string | null;
    is_built_in: boolean;
    scope: 'global' | 'org';
    org_id: number | null;
    org: { id: number; name: string } | null;
    assigned_count: number;
    permissions: RolePermission[];
}

/** Envelope returned by `GET /api/admin/roles/`.
 *  Built-ins are returned once (never paginated); custom roles live in `results`. */
export interface RolesListResponse {
    built_in_roles: GetRoleResponse[];
    results: GetRoleResponse[];
    count: number;
    next: string | null;
    previous: string | null;
}

export interface CreateRoleRequest {
    org_id: number;
    name: string;
    description?: string | null;
    permissions: RolePermission[];
    entity_permission_changes?: EntityPermissionChange[];
    give_actions_everywhere?: GiveActionsEverywhere[];
    remove_actions_everywhere?: RemoveActionsEverywhere[];
    /** Required when `permissions` removes an action: true keeps it on existing items, false removes it from them too. */
    keep_existing_item_actions?: boolean;
}

export interface UpdateRoleRequest {
    name?: string;
    description?: string | null;
    permissions?: RolePermission[];
    entity_permission_changes?: EntityPermissionChange[];
    /** An item named in `entity_permission_changes` keeps that change. */
    give_actions_everywhere?: GiveActionsEverywhere[];
    /** An item named in `entity_permission_changes` keeps that change. */
    remove_actions_everywhere?: RemoveActionsEverywhere[];
    /** Required when `permissions` removes an action: true keeps it on existing items, false removes it from them too. */
    keep_existing_item_actions?: boolean;
}

/** Response of `PATCH /api/admin/roles/{id}/?dry_run=true`: what the save would change, one line each. */
export interface RoleAccessChangeSummary {
    changed: boolean;
    summary: string[];
}

/** Body of `POST /api/admin/roles/{id}/duplicate/`. `org_id` is required for a built-in source role. */
export interface DuplicateRoleRequest {
    name: string;
    description?: string | null;
    org_id?: number;
}

export interface DuplicateRoleResponse extends GetRoleResponse {
    /** False for a copy into another organization: it gets the Default Actions only, no rules on items. */
    entity_permissions_copied: boolean;
}

/** One item in the role editor with the actions of the edited role. */
export interface RoleEntityPermissionRow {
    entity_id: number;
    name: string;
    actions: ActionCode[];
    source: 'own' | 'inherited' | 'default_actions';
    /** What the caller may turn on in an own rule of this item; empty for a built-in role. */
    editable_actions: ActionCode[];
}

/** One file or folder in the role editor. */
export interface RoleFileEntityPermissionRow extends RoleEntityPermissionRow {
    path: string;
    item_type: 'file' | 'folder';
    /** The folder whose rule gives `actions`, when `source` is inherited. */
    inherited_from: string | null;
    /** The folder holds an item the caller can view whose own rule differs from the folder. */
    items_inside_differ: boolean;
    /** How many own rules the role has inside the folder, hidden ones included; 0 for a file. */
    own_rules_inside: number;
}

export interface AffectedUser {
    user_id: number;
    email: string;
    display_name: string;
}

/** Response for `DELETE /api/admin/roles/{id}/?dry_run=true`. */
export interface DeleteRolePreviewResponse {
    role_id: number;
    assigned_count: number;
    affected_users: AffectedUser[];
}

/** Response for `DELETE /api/admin/roles/{id}/`. */
export interface DeleteRoleResponse {
    reassigned_count: number;
}
