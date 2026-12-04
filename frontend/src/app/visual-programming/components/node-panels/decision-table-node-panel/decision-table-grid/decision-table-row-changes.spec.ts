import { NodeType } from '@shared/models';

import { ConditionGroup } from '../../../../core/models/decision-table.model';
import { rowMarkOf } from '../../shared/condition-group-row-marks/condition-group-row-marks';
import { conditionGroupsDiff } from '../../shared/condition-group-row-marks/condition-group-row-marks.testing';
import { decisionTableRowChanges } from './decision-table-row-changes';

// What a restore does to the rows of a Decision Table grid, from the real diff of both sides. The grid numbers every
// row (`#`), an invalid one too, while the diff leaves invalid groups out: a canvas place is said by the grid's number.

function group(name: string, order: number, overrides: Partial<ConditionGroup> = {}): ConditionGroup {
    return {
        group_name: name,
        group_type: 'complex',
        expression: 'x > 0',
        conditions: [],
        manipulation: null,
        next_node: null,
        order,
        ...overrides,
    };
}

describe('decisionTableRowChanges', () => {
    it('places a moved and a removed group by the row numbers the canvas grid shows, an unsaved draft row counted', () => {
        // An unfinished row the canvas grid shows first: never saved, so the diff leaves it out.
        const draft = group('', 1, { expression: null, valid: false });
        const version = [group('b', 1), group('a', 2)];

        const changes = decisionTableRowChanges(
            conditionGroupsDiff(NodeType.TABLE, [draft, group('a', 2), group('b', 3), group(' gone ', 4)], version),
            version,
            () => null,
            (value) => `Node ${String(value)}`
        );

        expect(rowMarkOf(changes, version[0])?.hint).toMatch(/\b3\b/);
        expect(changes?.removed.map(({ group_name, order }) => ({ group_name, order }))).toEqual([
            { group_name: 'gone', order: 4 },
        ]);
    });
});
