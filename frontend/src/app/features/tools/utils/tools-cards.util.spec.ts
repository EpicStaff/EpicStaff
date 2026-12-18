import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { AuditCondition, AuditConditionGroup, AuditFilterOp } from '../../audit/models/audit-filter.models';
import { EMPTY_TOOLS_FILTER } from '../models/tool-filter.model';
import { CustomToolsPort } from '../pages/tools-list-page/components/tools-list/custom-tools.port';
import { PYTHON_TOOLS, STORAGE, STORAGE_READ, TOOL_LABELS } from './builtin-tool-labels.testing';
import { matchesToolFilter, ToolFieldMap, ToolFilterAdapter, ToolFilterContext } from './tools-cards.util';

interface FakeTool {
    id: number;
    fields: ToolFieldMap;
}

const adapter: ToolFilterAdapter<FakeTool> = {
    idOf: (tool) => tool.id,
    nameOf: (tool) => tool.fields['name']?.[0] ?? '',
    labelIdsOf: () => [],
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

describe('matchesToolFilter label picks on the Tools page with built-in labels', () => {
    /** The Python tools the Tools page lists for a label picked in the filter sidebar or the label sidebar. */
    function listed(pick: Pick<ToolFilterContext, 'sidebarLabelFilter'> & { includedLabelIds?: number[] }): string[] {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                CustomToolsPort,
            ],
        });
        const adapter = TestBed.inject(CustomToolsPort).filterAdapter;
        const context: ToolFilterContext = {
            filter: { ...EMPTY_TOOLS_FILTER, includedLabelIds: pick.includedLabelIds ?? null },
            sidebarLabelFilter: pick.sidebarLabelFilter,
            labelById: new Map(TOOL_LABELS.map((label) => [label.id, label])),
            searchTerm: '',
            usage: new Map(),
            applySourceFilter: true,
        };
        return PYTHON_TOOLS.filter((tool) => matchesToolFilter(tool, context, adapter)).map((tool) => tool.name);
    }

    it.each<[string, Parameters<typeof listed>[0], string[]]>([
        [
            'a parent label in the filter sidebar matches the tools carrying its child labels',
            { sidebarLabelFilter: 'all', includedLabelIds: [STORAGE] },
            ['File Info Tool', 'File Create Tool'],
        ],
        [
            'a child label in the filter sidebar matches only its tools',
            { sidebarLabelFilter: 'all', includedLabelIds: [STORAGE_READ] },
            ['File Info Tool'],
        ],
        [
            'a parent label in the label sidebar matches the tools carrying its child labels',
            { sidebarLabelFilter: STORAGE },
            ['File Info Tool', 'File Create Tool'],
        ],
        ['Unlabeled leaves out tools with built-in labels', { sidebarLabelFilter: 'unlabeled' }, ['Bare Tool']],
    ])('%s', (_case, pick, expected) => {
        expect(listed(pick)).toEqual(expected);
    });
});
