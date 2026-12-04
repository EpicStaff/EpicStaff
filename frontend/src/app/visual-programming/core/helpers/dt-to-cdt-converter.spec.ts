import { NodeType } from '@shared/models';

import { ConditionGroup } from '../models/decision-table.model';
import { DecisionTableNodeModel } from '../models/node.model';
import { convertDecisionTableToCdt } from './dt-to-cdt-converter';

function group(fields: Partial<ConditionGroup> & { group_name: string }): ConditionGroup {
    return {
        group_type: 'simple',
        expression: null,
        conditions: [],
        manipulation: null,
        next_node: null,
        ...fields,
    };
}

function makeDtNode(conditionGroups: ConditionGroup[] = []): DecisionTableNodeModel {
    return {
        id: 'dt-id-1',
        backendId: 100,
        nodeUuid: '00000000-0000-4000-8000-0000000000d7',
        type: NodeType.TABLE,
        node_name: 'My DT',
        position: { x: 100, y: 200 },
        size: { width: 330, height: 300 },
        ports: null,
        input_map: { key: 'value' },
        output_variable_path: 'some.path',
        nodeNumber: 5,
        data: {
            name: 'My DT',
            table: {
                default_next_node: 'node-abc',
                next_error_node: 'node-err',
                condition_groups: conditionGroups,
            },
        },
    };
}

describe('convertDecisionTableToCdt', () => {
    it('makes a new classification table node in the decision table place, keeping its name, wiring and routing targets', () => {
        const decisionTable = makeDtNode();

        const { node } = convertDecisionTableToCdt(decisionTable);

        expect(node).toEqual(
            expect.objectContaining({
                type: NodeType.CLASSIFICATION_TABLE,
                backendId: null,
                node_name: 'My DT',
                position: { x: 100, y: 200 },
                input_map: { key: 'value' },
                output_variable_path: 'some.path',
                nodeNumber: 5,
            })
        );
        expect(node.data.table).toEqual(
            expect.objectContaining({ default_next_node: 'node-abc', next_error_node: 'node-err' })
        );
        // A new node, not the decision table under another type, so the save creates a new record.
        expect(node.id).not.toBe('dt-id-1');
        expect(node.nodeUuid).toEqual(expect.any(String));
        expect(node.nodeUuid).not.toBe('00000000-0000-4000-8000-0000000000d7');
    });

    it.each<[string, ConditionGroup[], Pick<ConditionGroup, 'group_name' | 'route_code'>[]]>([
        [
            'derives a route code from the group name',
            [group({ group_name: 'Is Premium' })],
            [{ group_name: 'Is Premium', route_code: 'Route code for Is Premium' }],
        ],
        [
            'keeps a route code already set',
            [group({ group_name: 'Check', route_code: 'existing-code' })],
            [{ group_name: 'Check', route_code: 'existing-code' }],
        ],
        [
            // The classification table requires a group name; an invalid unnamed row becomes visible.
            'names an unnamed group, shown even though the decision table marked it invalid',
            [group({ group_name: '', valid: false })],
            [{ group_name: 'Condition 1', route_code: 'Route code for condition 1' }],
        ],
        [
            'makes repeated names and route codes unique by row number',
            [
                group({ group_name: 'Same', route_code: 'duplicate' }),
                group({ group_name: 'Same', route_code: 'duplicate' }),
            ],
            [
                { group_name: 'Same', route_code: 'duplicate' },
                { group_name: 'Same 2', route_code: 'duplicate 2' },
            ],
        ],
    ])('%s', (_case, conditionGroups, expectedGroups) => {
        const { node } = convertDecisionTableToCdt(makeDtNode(conditionGroups));

        expect(node.data.table.condition_groups).toEqual(
            expectedGroups.map((expected) => expect.objectContaining({ ...expected, valid: true }))
        );
    });

    it('maps each decision table row port to the route port the new node shows, so its edges can move over', () => {
        const decisionTable = makeDtNode([
            group({ group_name: 'Check A' }),
            group({ group_name: 'B', route_code: 'go' }),
            group({ group_name: '', valid: false }),
        ]);

        const { node, portIdMap } = convertDecisionTableToCdt(decisionTable);

        expect(portIdMap).toEqual({
            'dt-id-1_decision-out-check-a': `${node.id}_decision-route-route-code-for-check-a`,
            'dt-id-1_decision-out-b': `${node.id}_decision-route-go`,
            'dt-id-1_decision-out-': `${node.id}_decision-route-route-code-for-condition-3`,
        });
        const portIds = node.ports!.map((port) => port.id);
        expect(portIds).toEqual(expect.arrayContaining(Object.values(portIdMap)));
    });
});
