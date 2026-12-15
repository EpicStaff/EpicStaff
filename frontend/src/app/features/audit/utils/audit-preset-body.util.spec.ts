import {
    AuditFilterState,
    createAuditCondition,
    createAuditConditionGroup,
    DEFAULT_MATCH_SCOPE,
    EMPTY_AUDIT_FILTER,
} from '../models/audit-filter.models';
import { SESSION_FIELD_CATALOG } from '../models/audit-filter-options';
import { USER_ACTION_FIELD_CATALOG } from '../models/audit-user-action-filter-options';
import { buildPresetBody, mergeSavedFilterState, restorePresetState } from './audit-preset-body.util';

describe('audit preset body', () => {
    it('stores a sessions search as its request plus the panel state', () => {
        const state: AuditFilterState = { ...EMPTY_AUDIT_FILTER, kinds: ['event'] };

        expect(buildPresetBody(state, SESSION_FIELD_CATALOG)).toEqual({
            filters: { field: 'kind', op: 'in', value: ['event'] },
            match_scope: { ancestors: true, children: false, rows_before: 0 },
            ui_state: { version: 1, state },
        });
    });

    it('stores a query-mode search as a query and restores it unchanged', () => {
        const state: AuditFilterState = { ...EMPTY_AUDIT_FILTER, mode: 'query', query: 'status in ["failed"]' };

        const body = buildPresetBody(state, SESSION_FIELD_CATALOG);

        expect(body.query).toBe('status in ["failed"]');
        expect(body.filters).toBeUndefined();
        expect(restorePresetState(body, SESSION_FIELD_CATALOG)).toEqual(state);
    });

    it('fills the fields a preset saved before they existed', () => {
        // saved before mode, query and most of the match scope existed
        const saved: Partial<AuditFilterState> = { ...EMPTY_AUDIT_FILTER, kinds: ['node'] };
        delete saved.mode;
        delete saved.query;
        saved.matchScope = { children: true } as AuditFilterState['matchScope'];

        expect(
            restorePresetState({ ui_state: { version: 1, state: saved as AuditFilterState } }, SESSION_FIELD_CATALOG)
        ).toEqual({
            ...EMPTY_AUDIT_FILTER,
            kinds: ['node'],
            matchScope: { ...DEFAULT_MATCH_SCOPE, children: true },
        });
    });

    it('opens a preset created with only a query as a query with the default match scope', () => {
        expect(restorePresetState({ query: 'name == "Session Start"' }, SESSION_FIELD_CATALOG)).toEqual({
            ...EMPTY_AUDIT_FILTER,
            mode: 'query',
            query: 'name == "Session Start"',
        });
    });

    it('restores the match scope of a preset created with only a query', () => {
        const restored = restorePresetState(
            { query: 'name == "Session Start"', match_scope: { children: true, rows_before: 5 } },
            SESSION_FIELD_CATALOG
        );

        expect(restored?.matchScope).toEqual({
            children: true,
            rowsBeforeEnabled: true,
            rowsBefore: 5,
            fullSessionHistory: false,
        });
    });

    it('cannot restore a preset created with only raw filters', () => {
        expect(
            restorePresetState({ filters: { field: 'kind', op: 'in', value: ['event'] } }, SESSION_FIELD_CATALOG)
        ).toBeNull();
    });
});

describe('user actions preset body', () => {
    it('stores the search without a match scope, which only sessions accept', () => {
        const state: AuditFilterState = {
            ...EMPTY_AUDIT_FILTER,
            selections: { action: { op: 'in', values: ['deleted'] } },
        };

        expect(buildPresetBody(state, USER_ACTION_FIELD_CATALOG)).toEqual({
            filters: { field: 'action', op: 'in', value: ['deleted'] },
            ui_state: { version: 1, state },
        });
    });

    it('restores the picked flows, members, target types and ID filter a preset was saved with', () => {
        const state: AuditFilterState = {
            ...EMPTY_AUDIT_FILTER,
            selections: {
                actor_user_id: { op: 'not_in', values: ['7'] },
                target_type: { op: 'not_in', values: ['python node'] },
                flow_id: { op: 'in', values: ['12', '15'] },
            },
            idFilters: { number: { ...EMPTY_AUDIT_FILTER.id, mode: 'range', from: '5', to: '9' } },
        };

        const restored = restorePresetState(
            buildPresetBody(state, USER_ACTION_FIELD_CATALOG),
            USER_ACTION_FIELD_CATALOG
        );

        expect(restored?.selections).toEqual(state.selections);
        expect(restored?.idFilters).toEqual(state.idFilters);
    });

    it('drops the fields of a preset the Builder no longer offers in that shape', () => {
        const typed = (value: string) => [
            {
                ...createAuditConditionGroup(['contains']),
                conditions: [{ ...createAuditCondition(['contains']), value }],
            },
        ];
        const restored = restorePresetState(
            {
                ui_state: {
                    version: 1,
                    state: {
                        ...EMPTY_AUDIT_FILTER,
                        selections: { action: { op: 'in', values: ['deleted'] } },
                        idFilters: { target_id: { ...EMPTY_AUDIT_FILTER.id, value: '3' } },
                        textConditions: {
                            actor_email: typed('ann'),
                            // typed conditions before Target type became a picked list
                            target_type: typed('flow'),
                            parent_type: typed('flow'),
                            parent_name: typed('Billing'),
                            target_name: typed('Invoice'),
                        },
                    },
                },
            },
            USER_ACTION_FIELD_CATALOG
        );

        expect(restored?.selections).toEqual({ action: { op: 'in', values: ['deleted'] } });
        expect(restored?.idFilters).toEqual({});
        expect(Object.keys(restored?.textConditions ?? {})).toEqual(['target_name']);
    });
});

// A preset made through the API or an import, or a filter left in localStorage, can hold any JSON: the server
// only checks that the panel state is an object. A wrong-typed field must not reach the panel or the chips.
describe('saved filter state with wrong-typed fields', () => {
    it.each<[string, Record<string, unknown>, keyof AuditFilterState, unknown]>([
        ['a null flow', { flow: null }, 'flow', { op: 'in', values: [] }],
        ['a numeric search text', { searchText: 5 }, 'searchText', ''],
        ['kinds given as a string', { kinds: 'event' }, 'kinds', []],
        ['a numeric start date', { dateFrom: 3 }, 'dateFrom', null],
        ['a null condition group list', { task: null }, 'task', EMPTY_AUDIT_FILTER.task],
        ['selections given as a list', { selections: [] }, 'selections', undefined],
        ['text conditions given as a string', { textConditions: 'x' }, 'textConditions', undefined],
        ['flow values that are null', { flow: { op: 'not_in', values: null } }, 'flow', { op: 'not_in', values: [] }],
        [
            'an agent operator that is a number',
            { agent: { op: 5, values: ['7'] } },
            'agent',
            { op: 'in', values: ['7'] },
        ],
        ['a numeric token value', { tokens: { op: 'lt', value: 7 } }, 'tokens', { op: 'lt', value: '' }],
        [
            'an ID range start that is null',
            { id: { mode: 'range', from: null, to: '9', value: '', values: [] } },
            'id',
            { mode: 'range', from: '', to: '9', value: '', values: [] },
        ],
        [
            'match scope switches given as strings',
            { matchScope: { children: 'yes', rowsBeforeEnabled: true, rowsBefore: '5', fullSessionHistory: true } },
            'matchScope',
            { children: false, rowsBeforeEnabled: true, rowsBefore: 1, fullSessionHistory: true },
        ],
        [
            'a picked list entry with no operator or values',
            { selections: { action: {} } },
            'selections',
            { action: { op: 'in', values: [] } },
        ],
        [
            'a picked list entry that is not an object, keeping its valid neighbour',
            { selections: { action: 'x', target_type: { op: 'not_in', values: ['flow'] } } },
            'selections',
            { target_type: { op: 'not_in', values: ['flow'] } },
        ],
        ['a text condition entry that is null', { textConditions: { target_name: null } }, 'textConditions', {}],
        [
            'an ID filter entry with missing and wrong-typed fields',
            { idFilters: { number: { mode: 'range', from: 5 } } },
            'idFilters',
            { number: { mode: 'range', from: '', to: '', value: '', values: [] } },
        ],
    ])('falls back to the default for %s', (_case, saved, field, expected) => {
        const restored = mergeSavedFilterState(saved as Partial<AuditFilterState>);

        expect(restored[field]).toEqual(expected);
    });

    it('keeps every field of a well-formed saved state', () => {
        const saved: AuditFilterState = {
            ...EMPTY_AUDIT_FILTER,
            searchText: 'billing',
            kinds: ['event'],
            dateFrom: '2026-11-01T00:00:00Z',
            flow: { op: 'not_in', values: ['12'] },
            id: { mode: 'range', from: '5', to: '9', value: '', values: [] },
            tokens: { op: 'gte', value: '100' },
            matchScope: { children: true, rowsBeforeEnabled: true, rowsBefore: 4, fullSessionHistory: true },
            selections: { action: { op: 'in', values: ['deleted'] } },
            idFilters: { number: { ...EMPTY_AUDIT_FILTER.id, value: '3' } },
            textConditions: {
                target_name: [
                    {
                        ...createAuditConditionGroup(['contains']),
                        conditions: [{ ...createAuditCondition(['contains']), value: 'Invoice' }],
                    },
                ],
            },
        };

        expect(mergeSavedFilterState(saved)).toEqual(saved);
    });
});
