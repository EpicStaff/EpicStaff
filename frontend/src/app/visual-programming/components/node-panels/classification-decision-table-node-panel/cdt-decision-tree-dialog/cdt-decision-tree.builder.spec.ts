import { ConditionGroup } from '../../../../core/models/decision-table.model';
import {
    buildCdtDecisionTree,
    CdtRouteTargetSources,
    resolveRouteTargetId,
    routePortIdsWithTarget,
} from './cdt-decision-tree.builder';
import { CdtDecisionTreeInput, CdtTree, CdtTreeEdge } from './cdt-decision-tree.model';

function row(overrides: Partial<ConditionGroup>): ConditionGroup {
    return {
        group_name: 'Condition 1',
        group_type: 'complex',
        expression: null,
        conditions: [],
        manipulation: null,
        next_node: null,
        ...overrides,
    };
}

function sources(overrides: Partial<CdtRouteTargetSources> = {}): CdtRouteTargetSources {
    return { nodeId: 'table', canvasRows: [], connections: [], ...overrides };
}

describe('resolveRouteTargetId', () => {
    it('reads the canvas row first, then the grid row, then a connection on the exact route code port', () => {
        const gridRow = row({ route_code: 'approve', next_node: 'grid-target' });

        expect(
            resolveRouteTargetId(
                gridRow,
                sources({ canvasRows: [row({ route_code: 'approve', next_node: 'canvas-target' })] })
            )
        ).toBe('canvas-target');
        expect(resolveRouteTargetId(gridRow, sources())).toBe('grid-target');
        // An unwired canvas row wins over the grid row's stale target.
        expect(
            resolveRouteTargetId(gridRow, sources({ canvasRows: [row({ route_code: 'approve', next_node: null })] }))
        ).toBeNull();

        const connections = [{ sourceNodeId: 'table', sourcePortId: 'table_decision-route-a-', targetNodeId: 'next' }];
        expect(resolveRouteTargetId(row({ route_code: 'A ' }), sources({ connections }))).toBe('next');
        expect(resolveRouteTargetId(row({ route_code: 'A' }), sources({ connections }))).toBeNull();
        expect(resolveRouteTargetId(row({ route_code: '  ', next_node: 'x' }), sources())).toBeNull();
    });

    it('finds the connection on the port a spaced, capitalised route code is slugged to', () => {
        const connections = [
            { sourceNodeId: 'table', sourcePortId: 'table_decision-route-needs-review', targetNodeId: 'review' },
        ];

        expect(resolveRouteTargetId(row({ route_code: 'Needs Review' }), sources({ connections }))).toBe('review');
    });

    it('does not borrow the canvas target of a different port that trims to the same code', () => {
        const canvasRows = [row({ route_code: 'A ', next_node: 'next' })];

        expect(resolveRouteTargetId(row({ route_code: 'A' }), sources({ canvasRows }))).toBeNull();
    });
});

describe('routePortIdsWithTarget', () => {
    it('collects the port ids that lead to a node, once each', () => {
        const rows = [
            row({ route_code: 'approve', next_node: 'a' }),
            row({ route_code: 'approve' }),
            row({ route_code: 'reject' }),
            row({ route_code: '' }),
        ];

        expect([...routePortIdsWithTarget(rows, sources())]).toEqual(['table_decision-route-approve']);
    });
});

function treeInput(overrides: Partial<CdtDecisionTreeInput> = {}): CdtDecisionTreeInput {
    return {
        nodeId: 'table',
        backendId: 7,
        nodeName: 'Triage',
        preCode: '',
        postCode: '',
        preInputMap: {},
        postInputMap: {},
        preOutputVariablePath: null,
        postOutputVariablePath: null,
        prompts: {},
        rows: [],
        canvasRows: [],
        defaultNextNode: null,
        errorNextNode: null,
        connections: [],
        nodes: [],
        defaultLlmConfig: null,
        llmConfigOptions: [],
        readOnly: false,
        ...overrides,
    };
}

function edgesFrom(tree: CdtTree, from: string): CdtTreeEdge[] {
    return tree.edges.filter((entry) => entry.from === from);
}

describe('buildCdtDecisionTree', () => {
    // Routing is resolved through `connections` only: which copy of `next_node` wins is not pinned here.
    it.each([
        ['an unwired route code: Continue rejoins the next rule', 'nowhere', 'row-1:decision', 'continue'],
        ['a route code wired to a node: Continue is ignored', 'approve', 'exit:route:terminator', 'flow'],
    ])('draws where a Continue rule goes after its manipulation for %s', (_label, routeCode, to, kind) => {
        const tree = buildCdtDecisionTree(
            treeInput({
                rows: [
                    row({
                        group_name: 'First',
                        route_code: routeCode,
                        continue_flag: true,
                        manipulation: 'x = 1',
                        order: 1,
                    }),
                    row({ group_name: 'Next', order: 2 }),
                ],
                connections: [
                    { sourceNodeId: 'table', sourcePortId: 'table_decision-route-approve', targetNodeId: 'n-approve' },
                ],
                nodes: [{ id: 'n-approve', node_name: 'Approver', backendId: 2 }],
            })
        );

        expect(edgesFrom(tree, 'row-0:manipulation')).toEqual([expect.objectContaining({ to, kind })]);
    });

    it('sends Continue on the last rule to the table default, not a rule that does not exist', () => {
        const tree = buildCdtDecisionTree(
            treeInput({ rows: [row({ group_name: 'Last', continue_flag: true, manipulation: 'x = 1' })] })
        );

        expect(edgesFrom(tree, 'row-0:manipulation')).toEqual([
            expect.objectContaining({ to: 'exit:default:terminator', kind: 'flow' }),
        ]);
    });
});
