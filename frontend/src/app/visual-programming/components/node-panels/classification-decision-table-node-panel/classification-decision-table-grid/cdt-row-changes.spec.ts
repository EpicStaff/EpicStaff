import { NodeType } from '@shared/models';

import { ConditionGroup } from '../../../../core/models/decision-table.model';
import {
    ConditionGroupGridRowChanges,
    rowMarkOf,
} from '../../shared/condition-group-row-marks/condition-group-row-marks';
import { conditionGroupsDiff } from '../../shared/condition-group-row-marks/condition-group-row-marks.testing';
import { cdtRowChanges } from './cdt-row-changes';

// What a restore does to the rows of a Classification Decision Table grid, from the real diff of both sides. Rule names
// may repeat in this table: each rule is matched to its own change, never by its name.

function rule(name: string, order: number, overrides: Partial<ConditionGroup> = {}): ConditionGroup {
    return {
        group_name: name,
        group_type: 'simple',
        expression: `x > ${order}`,
        conditions: [],
        manipulation: null,
        next_node: null,
        route_code: null,
        continue_flag: false,
        dock_visible: true,
        order,
        ...overrides,
    };
}

function rowChangesOf(canvas: ConditionGroup[], version: ConditionGroup[]): ConditionGroupGridRowChanges | null {
    return cdtRowChanges(conditionGroupsDiff(NodeType.CLASSIFICATION_TABLE, canvas, version), version, [], () => null);
}

describe('cdtRowChanges: rules with the same name', () => {
    it('matches each same-named rule to its own change, added or removed', () => {
        const changedSecond = [rule('Rule', 1), rule('Rule', 2, { expression: 'x > 9' })];
        const changes = rowChangesOf([rule('Rule', 1), rule('Rule', 2)], changedSecond);
        expect(changedSecond.map((group) => rowMarkOf(changes, group)?.status ?? null)).toEqual([null, 'changed']);

        const added = [rule('Rule', 1), rule('Rule', 2)];
        expect(added.map((group) => rowMarkOf(rowChangesOf([rule('Rule', 1)], added), group)?.status ?? null)).toEqual([
            null,
            'added',
        ]);

        const kept = [rule('Rule', 1)];
        const removal = rowChangesOf([rule('Rule', 1), rule('Rule', 2, { expression: 'x < 0' })], kept);
        expect(removal?.removed.map(({ group_name, expression }) => ({ group_name, expression }))).toEqual([
            { group_name: 'Rule', expression: 'x < 0' },
        ]);
        expect(rowMarkOf(removal, kept[0])).toBeNull();
    });
});
