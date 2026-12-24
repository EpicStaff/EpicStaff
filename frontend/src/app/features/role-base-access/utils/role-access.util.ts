import { Signal } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { ActionCode, CatalogAction, CatalogResponse, EntityKind, ResourceCode } from '@shared/models';
import { debounceTime, distinctUntilChanged, map } from 'rxjs';

import { catalogMatrixGroups, permissionKey } from '../components/permissions-table/permission-matrix.util';
import { RoleAccessCell } from '../components/role-access-row/role-access-row.component';
import { RoleAccessDraft, RoleAccessDraftResource, RoleAccessRowView } from '../services/role-access-draft';

/** A kind of item listed page by page; files are a tree of their own. */
export type FlatEntityKind = Exclude<EntityKind, 'file'>;

/** The kinds of item a resource type with a flat per-item list holds; files are a tree of their own. The arrays are
 *  constants, so the list a row expands into gets the same `entityKinds` on every change detection. */
export const FLAT_ENTITY_KINDS_OF_RESOURCE: ReadonlyMap<string, FlatEntityKind[]> = new Map<string, FlatEntityKind[]>([
    [ResourceCode.Flows, ['flow']],
    [ResourceCode.Agents, ['agent']],
    [ResourceCode.Tools, ['python_tool', 'mcp_tool']],
    [ResourceCode.KnowledgeSources, ['knowledge_source']],
    [ResourceCode.Secrets, ['secret']],
]);

/** How the texts name one item and many items of a resource type. */
export interface ItemNouns {
    one: string;
    many: string;
}

/** The item nouns of the resource types with rules on single items; any other type is named by its own label. */
export const ITEM_NOUNS_OF_RESOURCE: Partial<Record<string, ItemNouns>> = {
    [ResourceCode.Flows]: { one: 'flow', many: 'flows' },
    [ResourceCode.Agents]: { one: 'agent', many: 'agents' },
    [ResourceCode.Tools]: { one: 'tool', many: 'tools' },
    [ResourceCode.KnowledgeSources]: { one: 'knowledge source', many: 'knowledge sources' },
    [ResourceCode.Secrets]: { one: 'secret', many: 'secrets' },
    [ResourceCode.Files]: { one: 'file', many: 'files' },
};

const ENTITY_KINDS_OF_RESOURCE: ReadonlyMap<string, readonly EntityKind[]> = new Map<string, readonly EntityKind[]>([
    ...FLAT_ENTITY_KINDS_OF_RESOURCE,
    [ResourceCode.Files, ['file']],
]);

/** How long the item searches of the role editor wait after the last keystroke. */
const SEARCH_DEBOUNCE_MS = 300;

/** The resource type (matrix row code) whose items are of this kind. */
export function resourceOfEntityKind(kind: EntityKind): string {
    for (const [resourceCode, kinds] of ENTITY_KINDS_OF_RESOURCE) {
        if (kinds.includes(kind)) return resourceCode;
    }
    return kind;
}

/** The catalog's resource types as `RoleAccessDraft` needs them. */
export function roleAccessResources(catalog: CatalogResponse): RoleAccessDraftResource[] {
    return catalogMatrixGroups(catalog)
        .flatMap((group) => group.rows)
        .map((row) => ({
            code: row.code,
            kinds: row.expandable ? (ENTITY_KINDS_OF_RESOURCE.get(row.code) ?? []) : [],
            entityActions: row.entityActions,
        }));
}

/** The selection key (`<code>:<action>`) of every Default Action of every catalog resource type. */
export function defaultActionKeys(catalog: CatalogResponse, draft: RoleAccessDraft): string[] {
    return catalog.resource_types.flatMap((resourceType) =>
        [...draft.defaultActions(resourceType.code)].map((action) => permissionKey(resourceType.code, action))
    );
}

/** The search box's text as a search to run: trimmed, once typing pauses, only when it changed. Call it in an
 *  injection context (a field initializer). */
export function appliedSearchTerm(searchTerm: Signal<string>): Signal<string> {
    return toSignal(
        toObservable(searchTerm).pipe(
            debounceTime(SEARCH_DEBOUNCE_MS),
            map((term) => term.trim()),
            distinctUntilChanged()
        ),
        { initialValue: '' }
    );
}

/**
 * The cells of one item row: every catalog column, the dash where the item cannot hold the action. `locked` (a
 * read-only view, a built-in role, or nothing the admin may give on the item) disables every box. A box the admin
 * cannot tick says why in its hover and, for screen readers, in its name.
 */
export function itemAccessCells(
    columns: readonly CatalogAction[],
    holdable: ReadonlySet<ActionCode>,
    itemName: string,
    view: RoleAccessRowView,
    locked: boolean
): RoleAccessCell[] {
    return columns.map((column) => {
        const name = `${itemName}: ${column.label}`;
        if (!holdable.has(column.code)) {
            return { action: column.code, state: 'absent', disabled: true, tooltip: null, ariaLabel: name };
        }
        // Taking an action away is always allowed; giving one needs the admin to hold it on the item.
        const notGivable = !locked && view.disabledActions.has(column.code);
        const reason = notGivable ? `You don't have ${column.label} on this item, so you can't give it` : null;
        return {
            action: column.code,
            state: view.actions.has(column.code) ? 'on' : 'off',
            disabled: locked || notGivable,
            tooltip: reason,
            ariaLabel: reason ? `${name}. ${reason}` : name,
        };
    });
}
