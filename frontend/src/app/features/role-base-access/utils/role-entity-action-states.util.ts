import {
    ActionCode,
    CatalogAction,
    CatalogResponse,
    EntityKind,
    EntityPermissionChange,
    GetRoleResponse,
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

/** Actions taken off every own rule of the role, by kind of item (items not loaded included). */
export type RemovedEverywhere = ReadonlyMap<EntityKind, ReadonlySet<ActionCode>>;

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

/** The role's saved "Apply Default Actions to new {items}" values, by resource type. */
export function autoGrantOf(role: GetRoleResponse | null | undefined): ReadonlyMap<string, boolean> {
    return new Map(
        (role?.permissions ?? []).flatMap((entry) =>
            entry.auto_grant_new_entities === undefined
                ? []
                : [[entry.resource_type, entry.auto_grant_new_entities] as const]
        )
    );
}

/**
 * Whether all, some or none of the loaded items of each type hold each action, by cell key: what an item holds is its
 * pending change, else its own rule, else the (possibly unsaved) Default Actions. Files: a root folder whose items
 * inside differ makes every action "some", except one taken off every rule. A type without loaded items gets no entry
 * (its cells show the tick).
 */
export function entityActionStates(
    catalog: CatalogResponse,
    rows: RoleEntityRows,
    pending: readonly EntityPermissionChange[],
    selected: ReadonlySet<string>,
    removed: RemovedEverywhere = new Map()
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
            const differsInside = insideDiffers && !kinds.every((kind) => isRemoved(kind, removed.get(kind), action));
            const state: ResourceActionState =
                differsInside || (holding > 0 && holding < held.length)
                    ? 'some'
                    : holding === held.length
                      ? 'all'
                      : 'none';
            states.set(permissionKey(resourceType.code, action), state);
        }
    }
    return states;
}

/** A pending change of the role's rule on one item, with when it was made (see `RemovalOrder`). */
export interface OrderedRuleChange {
    change: EntityPermissionChange;
    order: number;
}

/** Actions unticked for every item, by kind, with when each was unticked: a removal narrows the changes made on
 *  single items before it; a change made after it wins, as a named item does in the save. */
export type RemovalOrder = ReadonlyMap<EntityKind, ReadonlyMap<ActionCode, number>>;

export function removedEverywhereOf(removals: RemovalOrder): RemovedEverywhere {
    return new Map(Array.from(removals, ([kind, actions]) => [kind, new Set(actions.keys())]));
}

/**
 * The kinds of item of the type with the actions their rules can hold out of `actions` (Create too on files, which
 * folders hold), so a removal names nothing else. Empty for a type without rules on single items.
 */
export function removableEverywhere(
    catalog: CatalogResponse,
    resourceCode: string,
    actions: readonly ActionCode[]
): [EntityKind, ActionCode[]][] {
    const holdable: readonly ActionCode[] = [
        ...(catalog.resource_types.find((resourceType) => resourceType.code === resourceCode)?.entity_actions ?? []),
        ...(resourceCode === ResourceCode.Files ? [ActionCode.Create] : []),
    ];
    const taken = actions.filter((action) => holdable.includes(action));
    if (taken.length === 0) return [];
    return (ENTITY_KINDS_OF_RESOURCE.get(resourceCode) ?? []).map((kind) => [kind, taken]);
}

/** The pending changes on single items, each without the actions unticked everywhere after it was made. */
export function changesAfterRemovals(
    changes: readonly OrderedRuleChange[],
    removals: RemovalOrder
): EntityPermissionChange[] {
    return changes.map(({ change, order }) => {
        const removedLater = Array.from(removals.get(change.entity_kind) ?? [])
            .filter(([, removedAt]) => removedAt > order)
            .map(([action]) => action);
        if (change.actions === null || removedLater.length === 0) return change;
        return { ...change, actions: narrowed(change.actions, removedLater) };
    });
}

/**
 * What removing the actions everywhere does to the loaded items without a pending change that hold some of them by
 * their own (or their folder's) rule: shown at once, never sent (the removal itself does it).
 */
export function itemsNarrowedEverywhere(
    rows: RoleEntityRows,
    pending: readonly EntityPermissionChange[],
    removed: RemovedEverywhere
): EntityPermissionChange[] {
    const pendingByItem = pendingLookup(pending);
    const changes: EntityPermissionChange[] = [];
    for (const [kind, actions] of removed) {
        for (const row of rows.get(kind) ?? []) {
            if (row.source === 'default_actions' || pendingByItem.has(itemKey(kind, row.entity_id))) continue;
            const kept = narrowed(row.actions, [...actions]);
            if (kept.length === row.actions.length) continue;
            changes.push({ entity_kind: kind, entity_id: row.entity_id, actions: kept });
        }
    }
    return changes;
}

/**
 * The pending changes the save still has to name: a change that only does to an item's own rule what removing the
 * actions everywhere does is left to that, so the summary counts it once instead of a line per item.
 */
export function changesBeyondRemovedEverywhere(
    rows: RoleEntityRows,
    pending: readonly EntityPermissionChange[],
    removed: RemovedEverywhere
): EntityPermissionChange[] {
    return pending.filter((change) => {
        const removedActions = removed.get(change.entity_kind);
        const actions = change.actions;
        if (!removedActions || actions === null || change.include_inside) return true;
        const row = rows.get(change.entity_kind)?.find((candidate) => candidate.entity_id === change.entity_id);
        if (row?.source !== 'own') return true;
        const expected = narrowed(row.actions, [...removedActions]);
        return !(expected.length === actions.length && expected.every((action) => actions.includes(action)));
    });
}

/** What a rule keeps when `removed` is taken off it: without View nothing, but a folder keeps Create (only folders
 *  hold Create). */
function narrowed(actions: readonly ActionCode[], removed: readonly ActionCode[]): ActionCode[] {
    const kept = actions.filter((action) => !removed.includes(action));
    if (!removed.includes(ActionCode.Read)) return kept;
    return kept.includes(ActionCode.Create) ? [ActionCode.Create] : [];
}

/** Whether taking `removed` off every rule leaves none holding `action`: taking View takes every action, but a
 *  folder keeps Create. */
function isRemoved(kind: EntityKind, removed: ReadonlySet<ActionCode> | undefined, action: ActionCode): boolean {
    if (!removed) return false;
    if (removed.has(action)) return true;
    return removed.has(ActionCode.Read) && !(kind === 'file' && action === ActionCode.Create);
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
