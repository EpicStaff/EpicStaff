import {
    ActionCode,
    CatalogAction,
    CatalogResponse,
    EntityKind,
    EntityPermissionChange,
    ResourceCode,
    RoleEntityPermissionRow,
    RoleFileEntityPermissionRow,
} from '@shared/models';
import { setToRolePermissions } from '@shared/utils';
import { catchError, forkJoin, map, Observable, of } from 'rxjs';

import { ResourceActionState } from '../components/permissions-table/permission-matrix.model';
import { permissionKey } from '../components/permissions-table/permission-matrix.util';
import { RoleEntityPermissionsApiService } from '../services/admin/role-entity-permissions-api.service';

type FlatEntityKind = Exclude<EntityKind, 'file'>;

/** The kinds of item a resource type with a flat per-item list holds; files are a tree of their own. The arrays are
 *  constants, so the list a row expands into gets the same `entityKinds` on every change detection. */
export const FLAT_ENTITY_KINDS_OF_RESOURCE: ReadonlyMap<string, FlatEntityKind[]> = new Map<string, FlatEntityKind[]>([
    [ResourceCode.Flows, ['flow']],
    [ResourceCode.Agents, ['agent']],
    [ResourceCode.Tools, ['python_tool', 'mcp_tool']],
    [ResourceCode.KnowledgeSources, ['knowledge_source']],
    [ResourceCode.Secrets, ['secret']],
]);

const ENTITY_KINDS_OF_RESOURCE: ReadonlyMap<string, readonly EntityKind[]> = new Map<string, readonly EntityKind[]>([
    ...FLAT_ENTITY_KINDS_OF_RESOURCE,
    [ResourceCode.Files, ['file']],
]);

/** The page size of the one load the action states are computed from (the backend maximum). */
const STATES_PAGE_SIZE = 200;

/** The items of each kind the role editor loaded, with the edited role's actions: every flat kind, the files root. */
export type RoleEntityRows = ReadonlyMap<
    EntityKind,
    readonly (RoleEntityPermissionRow | RoleFileEntityPermissionRow)[]
>;

/** The resource type (matrix row code) whose items are of this kind. */
export function resourceOfEntityKind(kind: EntityKind): string {
    for (const [resourceCode, kinds] of ENTITY_KINDS_OF_RESOURCE) {
        if (kinds.includes(kind)) return resourceCode;
    }
    return kind;
}

/**
 * Loads, once, what the role holds on the items: each flat kind as one page of up to 200 items, and the files root.
 * A kind that fails to load is left empty, so its cells show the Default Actions tick.
 */
export function loadRoleEntityRows(
    api: RoleEntityPermissionsApiService,
    roleId: number,
    orgId?: number
): Observable<RoleEntityRows> {
    // ponytail: one page per kind; a type with more than 200 items is judged by the first 200 (the editor assumes
    // about 100 per type). Load every page when that stops holding.
    const flat = [...FLAT_ENTITY_KINDS_OF_RESOURCE.values()].flat().map((kind) =>
        api.listEntities(roleId, kind, { pageSize: STATES_PAGE_SIZE, orgId }).pipe(
            map((page): [EntityKind, readonly RoleEntityPermissionRow[]] => [kind, page.results]),
            catchError(() => of<[EntityKind, readonly RoleEntityPermissionRow[]]>([kind, []]))
        )
    );
    const files = api.listFiles(roleId, '', orgId).pipe(
        map((rows): [EntityKind, readonly RoleFileEntityPermissionRow[]] => ['file', rows]),
        catchError(() => of<[EntityKind, readonly RoleFileEntityPermissionRow[]]>(['file', []]))
    );
    return forkJoin([...flat, files]).pipe(map((entries) => new Map(entries)));
}

/** The Default Actions of each resource type in the selection (`<code>:<action>` keys). */
export function defaultActionsByResource(selected: ReadonlySet<string>): ReadonlyMap<string, ReadonlySet<ActionCode>> {
    const byResource = new Map<string, ReadonlySet<ActionCode>>(
        [...ENTITY_KINDS_OF_RESOURCE.keys()].map((resourceCode) => [resourceCode, new Set<ActionCode>()])
    );
    for (const entry of setToRolePermissions(new Set(selected))) {
        byResource.set(entry.resource_type, new Set(entry.actions));
    }
    return byResource;
}

/** The columns of a per-item list or tree, by resource type: the catalog's actions an item can hold. */
export function entityActionColumns(catalog: CatalogResponse): ReadonlyMap<string, CatalogAction[]> {
    const columns = new Map<string, CatalogAction[]>();
    for (const resourceType of catalog.resource_types) {
        const entityActions: readonly ActionCode[] = resourceType.entity_actions;
        columns.set(
            resourceType.code,
            catalog.actions.filter((action) => entityActions.includes(action.code))
        );
    }
    return columns;
}

/**
 * Whether all, some or none of the loaded items of each type hold each action, by cell key: what an item holds is its
 * pending change, else its own rule, else the (possibly unsaved) Default Actions. Files: a root folder whose items
 * inside differ makes every action "some". A type without loaded items gets no entry (its cells show the tick).
 */
export function entityActionStates(
    catalog: CatalogResponse,
    rows: RoleEntityRows,
    pending: readonly EntityPermissionChange[],
    selected: ReadonlySet<string>
): ReadonlyMap<string, ResourceActionState> {
    const defaults = defaultActionsByResource(selected);
    const pendingByItem = pendingLookup(pending);
    const states = new Map<string, ResourceActionState>();
    for (const resourceType of catalog.resource_types) {
        const kinds = ENTITY_KINDS_OF_RESOURCE.get(resourceType.code) ?? [];
        const resourceDefaults = defaults.get(resourceType.code) ?? new Set<ActionCode>();
        const held: ReadonlySet<ActionCode>[] = [];
        let insideDiffers = false;
        for (const kind of kinds) {
            for (const row of rows.get(kind) ?? []) {
                const change = pendingByItem.get(itemKey(kind, row.entity_id));
                held.push(heldActions(row, change, resourceDefaults));
                if ('items_inside_differ' in row && row.items_inside_differ && !change?.include_inside) {
                    insideDiffers = true;
                }
            }
        }
        if (held.length === 0) continue;
        for (const action of resourceType.entity_actions) {
            const holding = held.filter((actions) => actions.has(action)).length;
            const state: ResourceActionState =
                insideDiffers || (holding > 0 && holding < held.length)
                    ? 'some'
                    : holding === held.length
                      ? 'all'
                      : 'none';
            states.set(permissionKey(resourceType.code, action), state);
        }
    }
    return states;
}

/**
 * The changes that take `actions` away from every loaded item of the type that holds one of them by its own rule (or
 * a pending one); taking View away leaves no access. Items on Default Actions follow the Default Actions anyway.
 */
export function withoutActionsOnItems(
    rows: RoleEntityRows,
    pending: readonly EntityPermissionChange[],
    resourceCode: string,
    actions: readonly ActionCode[]
): EntityPermissionChange[] {
    const pendingByItem = pendingLookup(pending);
    const changes: EntityPermissionChange[] = [];
    for (const kind of ENTITY_KINDS_OF_RESOURCE.get(resourceCode) ?? []) {
        for (const row of rows.get(kind) ?? []) {
            const change = pendingByItem.get(itemKey(kind, row.entity_id));
            const own = change ? change.actions : row.source === 'default_actions' ? null : row.actions;
            if (!own || !own.some((action) => actions.includes(action))) continue;
            const kept = actions.includes(ActionCode.Read) ? [] : own.filter((action) => !actions.includes(action));
            changes.push({ entity_kind: kind, entity_id: row.entity_id, actions: kept });
        }
    }
    return changes;
}

function heldActions(
    row: RoleEntityPermissionRow,
    change: EntityPermissionChange | undefined,
    defaults: ReadonlySet<ActionCode>
): ReadonlySet<ActionCode> {
    if (change) return change.actions === null ? defaults : new Set(change.actions);
    return row.source === 'default_actions' ? defaults : new Set(row.actions);
}

function pendingLookup(pending: readonly EntityPermissionChange[]): Map<string, EntityPermissionChange> {
    return new Map(pending.map((change) => [itemKey(change.entity_kind, change.entity_id), change]));
}

function itemKey(kind: EntityKind, entityId: number): string {
    return `${kind}:${entityId}`;
}
