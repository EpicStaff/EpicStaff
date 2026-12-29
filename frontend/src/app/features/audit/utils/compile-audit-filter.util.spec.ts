import {
    AuditConditionGroup,
    AuditConditionJoin,
    AuditFilterNode,
    AuditFilterOp,
    AuditFilterState,
    AuditIdFilter,
    createAuditCondition,
    EMPTY_AUDIT_FILTER,
} from '../models/audit-filter.models';
import { SESSION_FIELD_CATALOG } from '../models/audit-filter-options';
import { USER_ACTION_FIELD_CATALOG } from '../models/audit-user-action-filter-options';
import { compileAuditFilter } from './compile-audit-filter.util';
import { clearAuditFilterField } from './describe-audit-filter.util';

function group(join: AuditConditionJoin, ...values: string[]): AuditConditionGroup {
    return {
        id: values.join('-'),
        join,
        conditions: values.map((value) => ({ ...createAuditCondition(['contains']), value })),
    };
}

const leaf = (value: string) => ({ field: 'input', op: 'contains', value });

describe('audit condition groups', () => {
    it('compiles a single group exactly like the old flat list', () => {
        const { filters } = compileAuditFilter(
            { ...EMPTY_AUDIT_FILTER, input: [group('or', 'a', 'b')] },
            SESSION_FIELD_CATALOG
        );
        expect(filters).toEqual({ op: 'and', children: [leaf('a'), leaf('b')] });
    });

    it('skips a group with no usable condition', () => {
        const { filters } = compileAuditFilter(
            { ...EMPTY_AUDIT_FILTER, input: [group('and', ''), group('or', 'c')] },
            SESSION_FIELD_CATALOG
        );
        expect(filters).toEqual(leaf('c'));
    });

    it('folds three groups left to right in the compiled tree', () => {
        const state = { ...EMPTY_AUDIT_FILTER, input: [group('and', 'a', 'b'), group('or', 'c'), group('and', 'd')] };
        expect(compileAuditFilter(state, SESSION_FIELD_CATALOG).filters).toEqual({
            op: 'and',
            children: [{ op: 'or', children: [{ op: 'and', children: [leaf('a'), leaf('b')] }, leaf('c')] }, leaf('d')],
        });
    });
});

describe('audit started by filter', () => {
    it('compiles the chosen emails to a started_by leaf', () => {
        const state = { ...EMPTY_AUDIT_FILTER, startedBy: { op: 'not_in' as const, values: ['a@b.c'] } };

        expect(compileAuditFilter(state, SESSION_FIELD_CATALOG).filters).toEqual({
            field: 'started_by',
            op: 'not_in',
            value: ['a@b.c'],
        });
    });

    it('matches either the emails or a flow trigger for "is any of"', () => {
        const state = {
            ...EMPTY_AUDIT_FILTER,
            startedBy: { op: 'in' as const, values: ['dispatched_by_flow', 'a@b.c'] },
        };

        expect(compileAuditFilter(state, SESSION_FIELD_CATALOG).filters).toEqual({
            op: 'or',
            children: [
                { field: 'started_by', op: 'in', value: ['a@b.c'] },
                { field: 'trigger_type', op: 'in', value: ['dispatched_by_flow'] },
            ],
        });
    });

    it('excludes both the emails and a flow trigger for "is none of"', () => {
        const state = {
            ...EMPTY_AUDIT_FILTER,
            startedBy: { op: 'not_in' as const, values: ['dispatched_by_flow', 'a@b.c'] },
        };

        expect(compileAuditFilter(state, SESSION_FIELD_CATALOG).filters).toEqual({
            op: 'and',
            children: [
                { field: 'started_by', op: 'not_in', value: ['a@b.c'] },
                { field: 'trigger_type', op: 'not_in', value: ['dispatched_by_flow'] },
            ],
        });
    });

    it('clears the chosen emails', () => {
        const state = { ...EMPTY_AUDIT_FILTER, startedBy: { op: 'in' as const, values: ['a@b.c'] } };

        expect(clearAuditFilterField(state, 'startedBy').startedBy).toEqual(EMPTY_AUDIT_FILTER.startedBy);
    });
});

describe('audit query mode', () => {
    it('sends the trimmed query instead of the builder filters', () => {
        const result = compileAuditFilter(
            {
                ...EMPTY_AUDIT_FILTER,
                mode: 'query',
                query: '  status in ["failed"]  ',
                input: [group('and', 'ignored')],
            },
            SESSION_FIELD_CATALOG
        );
        expect(result.filters).toBeUndefined();
        expect(result.query).toBe('status in ["failed"]');
    });
});

describe('audit free-text search', () => {
    it('wraps the query and appends the text clause in query mode', () => {
        const { query, filters } = compileAuditFilter(
            {
                ...EMPTY_AUDIT_FILTER,
                mode: 'query',
                query: 'status in ["failed"]',
                searchText: 'boom',
            },
            SESSION_FIELD_CATALOG
        );
        expect(filters).toBeUndefined();
        expect(query).toBe('(status in ["failed"]) and text: "boom"');
    });

    it('sends only the text clause when the query is empty', () => {
        const { query } = compileAuditFilter(
            { ...EMPTY_AUDIT_FILTER, mode: 'query', query: ' ', searchText: 'boom' },
            SESSION_FIELD_CATALOG
        );
        expect(query).toBe('text: "boom"');
    });

    it('escapes double quotes in the text clause', () => {
        const { query } = compileAuditFilter(
            { ...EMPTY_AUDIT_FILTER, mode: 'query', searchText: 'say "hi"' },
            SESSION_FIELD_CATALOG
        );
        expect(query).toBe('text: "say \\"hi\\""');
    });

    it('ignores whitespace-only text in both modes', () => {
        expect(
            compileAuditFilter({ ...EMPTY_AUDIT_FILTER, searchText: '   ' }, SESSION_FIELD_CATALOG).filters
        ).toBeUndefined();
        expect(
            compileAuditFilter({ ...EMPTY_AUDIT_FILTER, mode: 'query', searchText: '   ' }, SESSION_FIELD_CATALOG).query
        ).toBeUndefined();
    });
});

describe('sessions filter compatibility', () => {
    const condition = (op: AuditFilterOp, value: string, key = '') => ({ ...createAuditCondition([op]), key, value });
    const sessionState: AuditFilterState = {
        ...EMPTY_AUDIT_FILTER,
        searchText: ' boom ',
        matchScope: { children: true, rowsBeforeEnabled: true, rowsBefore: 3, fullSessionHistory: false },
        kinds: ['event'],
        flow: { op: 'not_in', values: ['Billing'] },
        agent: { op: 'in', values: ['7'] },
        tool: { op: 'not_in', values: ['serper', 'scrape'] },
        id: { mode: 'range', from: '10', to: '20', value: '', values: [] },
        statuses: ['failed'],
        dateFrom: '2026-01-01T00:00:00.000Z',
        dateTo: '2026-02-01T00:00:00.000Z',
        nodeTypes: ['AGENT', 'PYTHON'],
        tokens: { op: 'gt', value: '100' },
        error: [{ id: 'error', join: 'or', conditions: [condition('is_not_empty', '')] }],
        input: [{ id: 'input', join: 'or', conditions: [condition('equals', 'x', 'order.id')] }],
        task: [{ id: 'task', join: 'or', conditions: [condition('contains', 'invoice')] }],
    };
    // captured from the sessions page before the user actions tab existed; key order included
    const compiledBefore =
        '{"filters":{"op":"and","children":[{"field":"__text__","op":"contains","value":"boom"},' +
        '{"field":"kind","op":"in","value":["event"]},{"field":"flow_name","op":"not_in","value":["Billing"]},' +
        '{"field":"agent","op":"in","value":[7]},{"op":"not","child":{"op":"or","children":[' +
        '{"field":"details.data.name","op":"equals","value":"serper"},' +
        '{"field":"details.data.name","op":"equals","value":"scrape"}]}},' +
        '{"field":"session_id","op":"gte","value":10},{"field":"session_id","op":"lte","value":20},' +
        '{"field":"status","op":"in","value":["failed"]},' +
        '{"field":"event_time","op":"gte","value":"2026-01-01T00:00:00.000Z"},' +
        '{"field":"event_time","op":"lte","value":"2026-02-01T00:00:00.000Z"},' +
        '{"field":"node_type","op":"in","value":["AGENT","PYTHON"]},' +
        '{"field":"details.data.token_usage.total_tokens","op":"gt","value":100},' +
        '{"field":"error","op":"is_not_empty","value":null},' +
        '{"field":"input.order.id","op":"equals","value":"x"},' +
        '{"field":"task","op":"contains","value":"invoice"}]},' +
        '"matchScope":{"ancestors":true,"children":true,"rows_before":3}}';

    it('sessions filter panel compiles the same filter as before', () => {
        expect(compileAuditFilter(sessionState, SESSION_FIELD_CATALOG)).toEqual(JSON.parse(compiledBefore));
    });
});

describe('user actions filter', () => {
    const conditions = (op: AuditFilterOp, value: string): AuditConditionGroup[] => [
        { id: 'group', join: 'or', conditions: [{ ...createAuditCondition([op]), value }] },
    ];

    it('compiles the catalog fields in catalog order, then the date, with no match scope', () => {
        const result = compileAuditFilter(
            {
                ...EMPTY_AUDIT_FILTER,
                searchText: 'ann',
                dateFrom: '2026-01-01T00:00:00.000Z',
                textConditions: { target_name: conditions('starts_with', 'Bill') },
                selections: { action: { op: 'not_in', values: ['signed_in', 'signed_out'] } },
            },
            USER_ACTION_FIELD_CATALOG
        );

        expect(result).toEqual({
            filters: {
                op: 'and',
                children: [
                    { field: '__text__', op: 'contains', value: 'ann' },
                    { field: 'action', op: 'not_in', value: ['signed_in', 'signed_out'] },
                    { field: 'target_name', op: 'starts_with', value: 'Bill' },
                    { field: 'event_time', op: 'gte', value: '2026-01-01T00:00:00.000Z' },
                ],
            },
        });
    });

    it('never sends a session filter left in the state', () => {
        const result = compileAuditFilter(
            {
                ...EMPTY_AUDIT_FILTER,
                kinds: ['event'],
                statuses: ['failed'],
                id: { ...EMPTY_AUDIT_FILTER.id, mode: 'equals', value: '5' },
            },
            USER_ACTION_FIELD_CATALOG
        );

        expect(result).toEqual({});
    });

    it.each([
        [
            'in',
            {
                op: 'or',
                children: [
                    {
                        op: 'and',
                        children: [
                            { field: 'target_type', op: 'equals', value: 'flow' },
                            { field: 'target_id', op: 'in', value: ['12', '15'] },
                        ],
                    },
                    {
                        op: 'and',
                        children: [
                            { field: 'parent_type', op: 'equals', value: 'flow' },
                            { field: 'parent_id', op: 'in', value: ['12', '15'] },
                        ],
                    },
                ],
            },
        ],
        [
            'not_in',
            {
                op: 'not',
                child: {
                    op: 'or',
                    children: [
                        {
                            op: 'and',
                            children: [
                                { field: 'target_type', op: 'equals', value: 'flow' },
                                { field: 'target_id', op: 'in', value: ['12', '15'] },
                            ],
                        },
                        {
                            op: 'and',
                            children: [
                                { field: 'parent_type', op: 'equals', value: 'flow' },
                                { field: 'parent_id', op: 'in', value: ['12', '15'] },
                            ],
                        },
                    ],
                },
            },
        ],
    ] as const)('compiles Flow %s to the flows themselves and everything inside them, by id', (op, expected) => {
        const result = compileAuditFilter(
            { ...EMPTY_AUDIT_FILTER, selections: { flow_id: { op, values: ['12', '15'] } } },
            USER_ACTION_FIELD_CATALOG
        );

        expect(result).toEqual({ filters: expected });
    });

    it.each(['in', 'not_in'] as const)('compiles User %s to the numeric actor user ids', (op) => {
        const result = compileAuditFilter(
            { ...EMPTY_AUDIT_FILTER, selections: { actor_user_id: { op, values: ['3', '41'] } } },
            USER_ACTION_FIELD_CATALOG
        );

        expect(result).toEqual({ filters: { field: 'actor_user_id', op, value: [3, 41] } });
    });

    it.each(['in', 'not_in'] as const)('compiles Target Type %s to the raw recorded types', (op) => {
        const result = compileAuditFilter(
            { ...EMPTY_AUDIT_FILTER, selections: { target_type: { op, values: ['flow', 'python code node'] } } },
            USER_ACTION_FIELD_CATALOG
        );

        expect(result).toEqual({ filters: { field: 'target_type', op, value: ['flow', 'python code node'] } });
    });

    it.each(['flow_id', 'actor_user_id', 'target_type'])('clears the %s picker and keeps the other fields', (field) => {
        const state: AuditFilterState = {
            ...EMPTY_AUDIT_FILTER,
            selections: { action: { op: 'in', values: ['created'] }, [field]: { op: 'in', values: ['5'] } },
        };

        const cleared = clearAuditFilterField(state, field);

        expect(compileAuditFilter(cleared, USER_ACTION_FIELD_CATALOG).filters).toEqual({
            field: 'action',
            op: 'in',
            value: ['created'],
        });
    });
});

describe('ID filter', () => {
    const idFilter = (change: Partial<AuditIdFilter>): AuditIdFilter => ({ ...EMPTY_AUDIT_FILTER.id, ...change });
    // each mode compiled onto `field`; the Sessions tab compiles the same modes onto session_id
    const modes = (field: string): [string, AuditIdFilter, AuditFilterNode | undefined][] => [
        [
            'range',
            idFilter({ mode: 'range', from: '5', to: '9' }),
            {
                op: 'and',
                children: [
                    { field, op: 'gte', value: 5 },
                    { field, op: 'lte', value: 9 },
                ],
            },
        ],
        ['range from only', idFilter({ mode: 'range', from: '5' }), { field, op: 'gte', value: 5 }],
        ['range to only', idFilter({ mode: 'range', to: '9' }), { field, op: 'lte', value: 9 }],
        ['more than', idFilter({ mode: 'gt', value: '5' }), { field, op: 'gt', value: 5 }],
        ['less than', idFilter({ mode: 'lt', value: '5' }), { field, op: 'lt', value: 5 }],
        ['exact', idFilter({ mode: 'equals', value: '5' }), { field, op: 'equals', value: 5 }],
        ['specific', idFilter({ mode: 'in', values: ['4', '7'] }), { field, op: 'in', value: [4, 7] }],
        ['empty', idFilter({ mode: 'gt' }), undefined],
    ];

    it.each(modes('number'))('compiles User actions %s onto number', (_mode, id, expected) => {
        const state: AuditFilterState = { ...EMPTY_AUDIT_FILTER, idFilters: { number: id } };

        expect(compileAuditFilter(state, USER_ACTION_FIELD_CATALOG).filters).toEqual(expected);
    });

    it('clears the user actions ID filter and keeps the other fields', () => {
        const state: AuditFilterState = {
            ...EMPTY_AUDIT_FILTER,
            idFilters: { number: idFilter({ mode: 'gt', value: '5' }) },
            selections: { action: { op: 'in', values: ['created'] } },
        };

        const cleared = clearAuditFilterField(state, 'number');

        expect(compileAuditFilter(cleared, USER_ACTION_FIELD_CATALOG).filters).toEqual({
            field: 'action',
            op: 'in',
            value: ['created'],
        });
    });
});
