import { AuditCondition, AuditConditionGroup, AuditFilterOp } from '../../audit/models/audit-filter.models';
import { EMPTY_TOOLS_FILTER } from '../models/tool-filter.model';
import { matchesToolFilter, ToolFieldMap, ToolFilterAdapter } from './tools-cards.util';

interface FakeTool {
    id: number;
    fields: ToolFieldMap;
}

const adapter: ToolFilterAdapter<FakeTool> = {
    idOf: (tool) => tool.id,
    nameOf: (tool) => tool.fields['name']?.[0] ?? '',
    labelIdsOf: () => [],
    favoriteOf: () => false,
    searchableTextOf: (tool) => Object.values(tool.fields).flat(),
    updatedAtOf: () => null,
    fieldTextsOf: (tool) => tool.fields,
};

function condition(op: AuditFilterOp, value: string, overrides: Partial<AuditCondition> = {}): AuditCondition {
    return { id: '1', join: 'and', key: '', op, value, ...overrides };
}

function group(...conditions: AuditCondition[]): AuditConditionGroup {
    return { id: 'g1', join: 'or', conditions };
}

function matches(fields: ToolFieldMap, customConditions: AuditConditionGroup[]): boolean {
    return matchesToolFilter(
        { id: 1, fields },
        {
            filter: { ...EMPTY_TOOLS_FILTER, customConditions },
            sidebarLabelFilter: 'all',
            labelById: new Map(),
            searchTerm: '',
            usage: new Map(),
            applySourceFilter: false,
        },
        adapter
    );
}

describe('matchesToolFilter custom conditions', () => {
    it.each<[AuditFilterOp, string, string, boolean]>([
        ['contains', 'hello', 'say Hello world', true],
        ['contains', 'hello', 'goodbye', false],
        ['equals', 'Hello', 'hello', true],
        ['equals', 'hello', 'hello world', false],
        ['not_equal', 'hello', 'hello', false],
        ['not_equal', 'hello', 'world', true],
        ['not_contains', 'hello', 'say hello', false],
        ['not_contains', 'hello', 'goodbye', true],
        ['starts_with', 'hel', 'hello', true],
        ['starts_with', 'hel', 'say hello', false],
        ['ends_with', 'llo', 'hello', true],
        ['ends_with', 'llo', 'hello!', false],
        ['is_empty', '', '', true],
        ['is_empty', '', 'not empty', false],
        ['is_not_empty', '', 'something', true],
        ['is_not_empty', '', '', false],
    ])('%s "%s" against "%s" matches: %s', (op, value, text, expected) => {
        expect(matches({ name: [text] }, [group(condition(op, value))])).toBe(expected);
    });

    it('keeps every tool while no condition has a value', () => {
        expect(matches({ name: ['Anything'] }, [group(condition('contains', ''))])).toBe(true);
    });

    it.each([
        ['and', 'foo bar baz', true],
        ['and', 'foo only', false],
        ['or', 'just bar', true],
        ['or', 'nothing', false],
    ] as const)('joins conditions in a group with %s: "%s" matches: %s', (join, text, expected) => {
        const conditions = group(condition('contains', 'foo'), condition('contains', 'bar', { join }));

        expect(matches({ name: [text] }, [conditions])).toBe(expected);
    });

    it.each([
        ['alpha', true],
        ['beta', true],
        ['gamma', false],
    ])('keeps a tool matching any one group: "%s" matches: %s', (text, expected) => {
        const groups = [group(condition('equals', 'alpha')), group(condition('equals', 'beta'))];

        expect(matches({ name: [text] }, groups)).toBe(expected);
    });

    describe('by field', () => {
        const fields: ToolFieldMap = {
            name: ['My Tool'],
            description: ['A useful description'],
            label: ['backend', 'api/rest'],
        };

        it.each([
            ['name', 'Tool', true],
            ['name', 'backend', false],
            ['label', 'backend', true],
            ['', 'useful', true],
            ['nonexistent', 'useful', true],
        ])('key "%s" containing "%s" matches: %s', (key, value, expected) => {
            expect(matches(fields, [group(condition('contains', value, { key }))])).toBe(expected);
        });
    });
});
