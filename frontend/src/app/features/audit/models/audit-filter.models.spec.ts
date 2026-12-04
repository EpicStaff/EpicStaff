import { AuditTextField } from './audit-domain.models';
import {
    AuditConditionGroup,
    catalogTextConditions,
    createAuditCondition,
    EMPTY_AUDIT_FILTER,
    removeAuditCondition,
} from './audit-filter.models';

function group(id: string, ...conditionIds: string[]): AuditConditionGroup {
    return {
        id,
        join: 'and',
        conditions: conditionIds.map((conditionId) => ({ ...createAuditCondition(['contains']), id: conditionId })),
    };
}

const conditionIds = (groups: AuditConditionGroup[]): [string, string[]][] =>
    groups.map((item) => [item.id, item.conditions.map((condition) => condition.id)]);

type RemoveCase = [string, AuditConditionGroup[], string, string, [string, string[]][]];

describe('removeAuditCondition', () => {
    it.each<RemoveCase>([
        ['drops a group emptied while others remain', [group('g1', 'a'), group('g2', 'b')], 'g1', 'a', [['g2', ['b']]]],
        ['keeps the only group, empty, when its last row goes', [group('g1', 'a')], 'g1', 'a', [['g1', []]]],
        [
            'removes the row only from the given group',
            [group('g1', 'same', 'x'), group('g2', 'same')],
            'g1',
            'same',
            [
                ['g1', ['x']],
                ['g2', ['same']],
            ],
        ],
    ])('%s', (_case, groups, groupId, conditionId, expected) => {
        expect(conditionIds(removeAuditCondition(groups, groupId, conditionId))).toEqual(expected);
    });
});

describe('catalogTextConditions', () => {
    const textField: AuditTextField = {
        kind: 'text',
        field: 'target_name',
        label: 'Target name',
        section: 'quick',
        operators: ['equals', 'not_equal'],
    };

    // a condition carrying an operator its field does not offer is still sent, and the backend rejects it
    it("starts an unset field with one condition on the field's first operator", () => {
        const groups = catalogTextConditions(EMPTY_AUDIT_FILTER, textField);

        expect(groups.flatMap((item) => item.conditions.map((condition) => condition.op))).toEqual(['equals']);
    });

    it('returns the conditions saved for the field', () => {
        const saved = [group('saved', 'a')];

        expect(
            catalogTextConditions({ ...EMPTY_AUDIT_FILTER, textConditions: { target_name: saved } }, textField)
        ).toBe(saved);
    });
});
