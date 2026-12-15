import { AuditCatalogField, AuditFieldCatalog } from '../models/audit-domain.models';
import {
    AuditConditionGroup,
    AuditFilterState,
    AuditMatchScopeState,
    DEFAULT_MATCH_SCOPE,
    EMPTY_AUDIT_FILTER,
    EMPTY_SELECTION,
    MAX_ROWS_BEFORE,
} from '../models/audit-filter.models';
import { AuditPresetBody } from '../models/audit-preset.models';
import { AuditMatchScope } from '../models/audit-session.models';
import { compileAuditFilter } from './compile-audit-filter.util';

export const AUDIT_PRESET_UI_STATE_VERSION = 1;

// The body is the domain's search request, so only a sessions preset carries a match scope.
export function buildPresetBody(state: AuditFilterState, catalog: AuditFieldCatalog): AuditPresetBody {
    const { filters, query, matchScope } = compileAuditFilter(state, catalog);
    return {
        filters,
        query,
        match_scope: matchScope,
        ui_state: { version: AUDIT_PRESET_UI_STATE_VERSION, state },
    };
}

// A preset made through the API or an import, or a filter left in localStorage, can hold any JSON, so every
// saved field is checked against its default: a missing or wrong-typed one takes the default instead.
// Condition groups are only checked to be a list.
export function mergeSavedFilterState(saved: unknown): AuditFilterState {
    const state: Record<string, unknown> = isPlainObject(saved) ? saved : {};
    return {
        ...mergeSameKind(state, EMPTY_AUDIT_FILTER),
        dateFrom: savedDate(state['dateFrom']),
        dateTo: savedDate(state['dateTo']),
        selections: savedCatalogMap(state['selections'], (entry) => savedObject(entry, EMPTY_SELECTION)),
        textConditions: savedCatalogMap(state['textConditions'], savedConditionGroups),
        idFilters: savedCatalogMap(state['idFilters'], (entry) => savedObject(entry, EMPTY_AUDIT_FILTER.id)),
    };
}

// Takes each field of `defaults` from `saved` when it has the same kind (string, number, boolean, list or object),
// comparing the fields of an object field the same way.
function mergeSameKind<T extends object>(saved: Record<string, unknown>, defaults: T): T {
    const merged = Object.entries(defaults).map(([field, fallback]: [string, unknown]): [string, unknown] => {
        const value = saved[field];
        if (isPlainObject(fallback)) {
            return [field, isPlainObject(value) ? mergeSameKind(value, fallback) : fallback];
        }
        return [field, hasSameKind(value, fallback) ? value : fallback];
    });
    return Object.fromEntries(merged) as T;
}

function hasSameKind(value: unknown, fallback: unknown): boolean {
    if (Array.isArray(fallback)) {
        return Array.isArray(value);
    }
    if (fallback === null) {
        return value === null;
    }
    return value !== null && typeof value === typeof fallback;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function savedDate(value: unknown): string | null {
    return typeof value === 'string' ? value : null;
}

// Keeps the entries of a catalog map that `restoreEntry` can restore, dropping the rest.
function savedCatalogMap<T>(
    value: unknown,
    restoreEntry: (entry: unknown) => T | undefined
): Record<string, T> | undefined {
    if (!isPlainObject(value)) {
        return undefined;
    }
    const restored = Object.entries(value).map(([field, entry]): [string, T | undefined] => [
        field,
        restoreEntry(entry),
    ]);
    return Object.fromEntries(restored.filter((item): item is [string, T] => item[1] !== undefined));
}

function savedObject<T extends object>(value: unknown, defaults: T): T | undefined {
    return isPlainObject(value) ? mergeSameKind(value, defaults) : undefined;
}

function savedConditionGroups(value: unknown): AuditConditionGroup[] | undefined {
    return Array.isArray(value) ? (value as AuditConditionGroup[]) : undefined;
}

// Keeps only the entries the catalog's Builder still offers in that shape, so a field removed or turned from
// typed conditions into a picked list is dropped instead of lingering unseen in the state.
function keepCatalogFields(state: AuditFilterState, catalog: AuditFieldCatalog): AuditFilterState {
    const keep = <T>(
        values: Record<string, T> | undefined,
        kinds: AuditCatalogField['kind'][]
    ): Record<string, T> | undefined => {
        if (!values) {
            return undefined;
        }
        const offered = catalog.builderFields.filter((item) => kinds.includes(item.kind));
        return Object.fromEntries(
            Object.entries(values).filter(([field]) => offered.some((item) => item.field === field))
        );
    };
    return {
        ...state,
        selections: keep(state.selections, ['select', 'lookup']),
        textConditions: keep(state.textConditions, ['text']),
        idFilters: keep(state.idFilters, ['id']),
    };
}

export function restorePresetState(body: AuditPresetBody, catalog: AuditFieldCatalog): AuditFilterState | null {
    const saved = body.ui_state?.state;
    if (saved) {
        return keepCatalogFields(mergeSavedFilterState(saved), catalog);
    }
    if (typeof body.query === 'string') {
        return {
            ...EMPTY_AUDIT_FILTER,
            mode: 'query',
            query: body.query,
            matchScope: restoreMatchScope(body.match_scope),
        };
    }
    return null;
}

function restoreMatchScope(scope: AuditMatchScope | undefined): AuditMatchScopeState {
    const rowsBefore = Math.trunc(scope?.rows_before ?? 0);
    const rowsBeforeEnabled = rowsBefore > 0;
    return {
        children: scope?.children ?? DEFAULT_MATCH_SCOPE.children,
        rowsBeforeEnabled,
        rowsBefore: rowsBeforeEnabled ? Math.min(rowsBefore, MAX_ROWS_BEFORE) : DEFAULT_MATCH_SCOPE.rowsBefore,
        fullSessionHistory: scope?.full_session_history ?? DEFAULT_MATCH_SCOPE.fullSessionHistory,
    };
}
