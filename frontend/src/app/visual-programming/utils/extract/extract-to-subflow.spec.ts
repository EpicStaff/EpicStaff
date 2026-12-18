import { NodeType } from '@shared/models';

import { FlowFileAccess } from '../../core/helpers/flow-file-access.util';
import { ConnectionModel } from '../../core/models/connection.model';
import { FlowModel } from '../../core/models/flow.model';
import { FlowFilePermission } from '../../core/models/flow-files.model';
import { AgentNodeModel, NodeModel, StartNodeModel, SubGraphNodeModel } from '../../core/models/node.model';
import { CustomPortId } from '../../core/models/port.model';
import { flowFilesAfterMove, NEW_FLOW_FILES } from '../flow-files-move';
import { extractToSubflow } from './extract-to-subflow';

/** The subflow's Flow files when the moved nodes use none. */
const NO_ROWS: FlowFilePermission[] = [];

function makeNode(id: string, type: NodeType, overrides: Partial<NodeModel> = {}): NodeModel {
    return {
        id,
        backendId: 100,
        nodeUuid: `node-uuid-${id}`,
        type,
        node_name: id,
        data: {} as NodeModel['data'],
        position: { x: 0, y: 0 },
        ports: null,
        input_map: {},
        output_variable_path: null,
        size: { width: 330, height: 60 },
        ...overrides,
    } as NodeModel;
}

function makeStartNode(initialState: Record<string, unknown> = {}): StartNodeModel {
    return {
        id: 'start-1',
        backendId: 1,
        nodeUuid: 'node-uuid-start-1',
        type: NodeType.START,
        node_name: '__start__',
        data: { initialState },
        position: { x: -200, y: 0 },
        ports: null,
        input_map: {},
        output_variable_path: null,
        size: { width: 125, height: 60 },
    };
}

function makeConnection(
    sourceNodeId: string,
    sourcePortRole: string,
    targetNodeId: string,
    targetPortRole: string
): ConnectionModel {
    const sourcePortId = `${sourceNodeId}_${sourcePortRole}` as CustomPortId;
    const targetPortId = `${targetNodeId}_${targetPortRole}` as CustomPortId;
    return {
        id: `${sourcePortId}+${targetPortId}`,
        category: 'default',
        sourceNodeId,
        targetNodeId,
        sourcePortId,
        targetPortId,
        behavior: 'fixed',
        type: 'segment',
        data: null,
    };
}

function tableNode(
    id: string,
    type: NodeType.TABLE | NodeType.CLASSIFICATION_TABLE,
    table: Record<string, unknown>
): NodeModel {
    return makeNode(id, type, {
        data: {
            name: id,
            table: { default_next_node: null, next_error_node: null, condition_groups: [], ...table },
        } as unknown as NodeModel['data'],
    });
}

function conditionGroup(overrides: Record<string, unknown>): Record<string, unknown> {
    return {
        group_name: 'g1',
        next_node: null,
        conditions: [],
        expression: null,
        manipulation: null,
        group_type: 'simple',
        ...overrides,
    };
}

interface TableRoutes {
    default_next_node: string | null;
    next_error_node: string | null;
    condition_groups: { next_node: string | null }[];
}

function routesOf(node: NodeModel): TableRoutes {
    return (node.data as unknown as { table: TableRoutes }).table;
}

function nodeNamed(flow: FlowModel, name: string): NodeModel {
    return flow.nodes.find((node) => node.node_name === name)!;
}

function edgesOf(flow: FlowModel): [string, string][] {
    return flow.connections.map((connection) => [connection.sourceNodeId, connection.targetNodeId]);
}

/** Port ids the connections of `flow` use that no node of `flow` has: such a connection cannot be drawn. */
function danglingPortIds(flow: FlowModel): string[] {
    const portIds = new Set(flow.nodes.flatMap((node) => (node.ports ?? []).map((port) => port.id)));
    return flow.connections
        .flatMap((connection) => [connection.sourcePortId, connection.targetPortId])
        .filter((portId) => !portIds.has(portId));
}

function subGraphNodeOf(flow: FlowModel): SubGraphNodeModel {
    return flow.nodes.find((node) => node.type === NodeType.SUBGRAPH) as SubGraphNodeModel;
}

describe('extractToSubflow', () => {
    it('copies the selection into a subflow whose Start leads to the nodes the parent flow entered it by', () => {
        const nodeA = makeNode('a', NodeType.TASK, { position: { x: 100, y: 0 } });
        const nodeB = makeNode('b', NodeType.TASK, { position: { x: 300, y: 0 } });
        const orphan = makeNode('orphan', NodeType.TASK, { position: { x: 100, y: 100 } });
        const parentFlow: FlowModel = {
            nodes: [makeStartNode(), nodeA, nodeB, orphan],
            connections: [
                makeConnection('start-1', 'start-start', 'a', 'task-in'),
                makeConnection('a', 'task-out', 'b', 'task-in'),
            ],
            storageFilePermissions: [],
        };

        const { subflowModel } = extractToSubflow(parentFlow, new Set(['a', 'b', 'orphan']), 'sg-1', 42, 1, NO_ROWS);

        const subflowStart = subflowModel.nodes.find((node) => node.type === NodeType.START)!;
        const [copyA, copyB, copyOrphan] = ['a', 'b', 'orphan'].map((name) => nodeNamed(subflowModel, name));
        expect(subflowModel.nodes).toHaveLength(4);
        for (const copy of [copyA, copyB, copyOrphan]) {
            expect(['a', 'b', 'orphan']).not.toContain(copy.id);
            expect(copy.backendId).toBeNull();
            expect([nodeA.nodeUuid, nodeB.nodeUuid, orphan.nodeUuid]).not.toContain(copy.nodeUuid);
        }
        expect(edgesOf(subflowModel)).toEqual([
            [copyA.id, copyB.id],
            [subflowStart.id, copyA.id],
        ]);
        expect(danglingPortIds(subflowModel)).toEqual([]);
    });

    it("gives a moved agent tasks without the source's ids, keeping their context on the copied tasks", () => {
        const agent = makeNode('agent', NodeType.AGENT, {
            data: {
                tasks: [
                    {
                        name: 'Draft',
                        instructions: 'Write a reply',
                        output_schema: {},
                        id: 900,
                        tempId: 'source-draft',
                        contextRefs: [],
                    },
                    {
                        name: 'Review',
                        instructions: 'Check the reply',
                        output_schema: {},
                        id: 901,
                        tempId: 'source-review',
                        contextRefs: [{ id: 900 }],
                    },
                ],
            } as unknown as NodeModel['data'],
        });
        const parentFlow: FlowModel = { nodes: [makeStartNode(), agent], connections: [], storageFilePermissions: [] };

        const { subflowModel } = extractToSubflow(parentFlow, new Set(['agent']), 'sg-1', 42, 1, NO_ROWS);

        // The backend refuses task ids of another node for a node it is creating.
        const [draft, review] = (nodeNamed(subflowModel, 'agent') as AgentNodeModel).data.tasks;
        expect([draft.id, review.id]).toEqual([undefined, undefined]);
        expect(review.contextRefs).toEqual([{ tempId: draft.tempId }]);
        expect([draft, review].map(({ name, instructions }) => [name, instructions])).toEqual([
            ['Draft', 'Write a reply'],
            ['Review', 'Check the reply'],
        ]);
        // The parent's canvas keeps the source agent until the subflow saves, and goes back to it if a save fails.
        const sourceTasks = (agent as AgentNodeModel).data.tasks;
        expect(sourceTasks.map(({ id, contextRefs }) => [id, contextRefs])).toEqual([
            [900, []],
            [901, [{ id: 900 }]],
        ]);
    });

    it('gives the subflow the Flow files rows the moved nodes use, with their actions, and the parent keeps its rows', () => {
        const parentRows: FlowFilePermission[] = [
            { storage_file: 12, actions: ['read', 'update'], reference_names: { storage_file: 'reports/' } },
            { storage_file: 21, actions: ['list', 'read'], reference_names: { storage_file: 'notes.txt' } },
        ];
        const reportBuilder = makeNode('report-builder', NodeType.PYTHON, { graphStorageFilePermissions: [12] });
        const parentFlow: FlowModel = {
            nodes: [makeStartNode(), reportBuilder],
            connections: [],
            storageFilePermissions: parentRows,
        };
        // As the flows page does: the reader holds every action of `reports/` in the parent flow.
        const parentAccess = new FlowFileAccess({
            storage_file_permissions: parentRows.map((row) => ({
                storage_file: row.storage_file,
                reference_names: { storage_file: row.reference_names!.storage_file! },
                actions: row.actions,
                entity_actions_allowed: ['list', 'read', 'update', 'delete'],
                used_by: [],
            })),
            nodes: [],
        });
        const subflowRows = flowFilesAfterMove(
            [reportBuilder],
            { rows: parentRows, access: parentAccess },
            NEW_FLOW_FILES
        )!;

        const { subflowModel, parentModel } = extractToSubflow(
            parentFlow,
            new Set(['report-builder']),
            'sg-1',
            42,
            1,
            subflowRows
        );

        expect(
            subflowModel.storageFilePermissions.map(({ storage_file, actions }) => ({ storage_file, actions }))
        ).toEqual([{ storage_file: 12, actions: ['read', 'update'] }]);
        expect(nodeNamed(subflowModel, 'report-builder').graphStorageFilePermissions).toEqual([12]);
        expect(parentModel.storageFilePermissions).toEqual(parentRows);
    });

    it('makes the subflow node that replaces the selection run inside the parent session', () => {
        const parentFlow: FlowModel = {
            nodes: [makeStartNode(), makeNode('a', NodeType.TASK, { position: { x: 100, y: 0 } })],
            connections: [makeConnection('start-1', 'start-start', 'a', 'task-in')],
            storageFilePermissions: [],
        };

        const { parentModel } = extractToSubflow(parentFlow, new Set(['a']), 'sg-1', 10, 1, NO_ROWS);

        expect(subGraphNodeOf(parentModel).separate_session).toBe(false);
    });

    it('replaces the selection in the parent: inbound edges lead to the subgraph node, outbound go', () => {
        const parentFlow: FlowModel = {
            nodes: [
                makeStartNode(),
                makeNode('before', NodeType.PYTHON),
                makeNode('picked', NodeType.TASK),
                makeNode('after', NodeType.PYTHON),
            ],
            connections: [
                makeConnection('start-1', 'start-start', 'before', 'python-in'),
                makeConnection('before', 'python-out', 'picked', 'task-in'),
                makeConnection('picked', 'task-out', 'after', 'python-in'),
                makeConnection('before', 'python-out', 'after', 'python-in'),
            ],
            storageFilePermissions: [],
        };

        // The parent's Start is never moved, even when selected.
        const selection = new Set(['start-1', 'picked']);
        const { parentModel, subflowModel } = extractToSubflow(parentFlow, selection, 'sg-1', 42, 1, NO_ROWS);

        expect(parentModel.nodes.map((node) => node.id)).toEqual(['start-1', 'before', 'after', 'sg-1']);
        expect(edgesOf(parentModel)).toEqual([
            ['start-1', 'before'],
            ['before', 'after'],
            ['before', 'sg-1'],
        ]);
        const subGraphPortIds = (subGraphNodeOf(parentModel).ports ?? []).map((port) => port.id);
        expect(subGraphPortIds).toContain(parentModel.connections[2].targetPortId);
        expect(subGraphNodeOf(parentModel).data.id).toBe(42);
        expect(subflowModel.nodes.map((node) => node.type)).toEqual([NodeType.START, NodeType.TASK]);
    });

    it('reroutes decision tables: a moved one to the moved copies, one left behind to the subgraph node', () => {
        const movedTable = tableNode('moved-table', NodeType.TABLE, {
            default_next_node: 'target',
            next_error_node: 'left-behind',
            condition_groups: [conditionGroup({ next_node: 'target' })],
        });
        const parentTable = tableNode('parent-table', NodeType.CLASSIFICATION_TABLE, {
            default_next_node: 'target',
            next_error_node: 'left-behind',
            condition_groups: [conditionGroup({ next_node: 'target' })],
        });
        const parentFlow: FlowModel = {
            nodes: [
                makeStartNode(),
                movedTable,
                parentTable,
                makeNode('target', NodeType.TASK),
                makeNode('left-behind', NodeType.TASK),
            ],
            connections: [],
            storageFilePermissions: [],
        };

        const { parentModel, subflowModel } = extractToSubflow(
            parentFlow,
            new Set(['moved-table', 'target']),
            'sg-1',
            42,
            1,
            NO_ROWS
        );

        const copyOfTarget = nodeNamed(subflowModel, 'target').id;
        const movedRoutes = routesOf(nodeNamed(subflowModel, 'moved-table'));
        expect(movedRoutes.default_next_node).toBe(copyOfTarget);
        expect(movedRoutes.next_error_node).toBeNull();
        expect(movedRoutes.condition_groups.map((group) => group.next_node)).toEqual([copyOfTarget]);
        const parentRoutes = routesOf(nodeNamed(parentModel, 'parent-table'));
        expect(parentRoutes.default_next_node).toBe('sg-1');
        expect(parentRoutes.next_error_node).toBe('left-behind');
        expect(parentRoutes.condition_groups.map((group) => group.next_node)).toEqual(['sg-1']);
    });

    it('gives the subgraph node the number it is given, and the moved nodes keep theirs', () => {
        const parentFlow: FlowModel = {
            nodes: [
                makeStartNode(),
                makeNode('a', NodeType.TASK, { nodeNumber: 3 }),
                makeNode('b', NodeType.TASK, { nodeNumber: 7 }),
            ],
            connections: [],
            storageFilePermissions: [],
        };

        const { parentModel, subflowModel } = extractToSubflow(parentFlow, new Set(['a', 'b']), 'sg-1', 42, 8, NO_ROWS);

        expect(subGraphNodeOf(parentModel).nodeNumber).toBe(8);
        expect(['a', 'b'].map((name) => nodeNamed(subflowModel, name).nodeNumber)).toEqual([3, 7]);
    });

    it.each<{
        case: string;
        initialState?: Record<string, unknown>;
        selected: NodeModel[];
        leftBehind?: NodeModel[];
        inputMap: Record<string, string>;
    }>([
        {
            case: 'keyed by the variable name, not the alias the node reads it under',
            selected: [makeNode('a', NodeType.TASK, { input_map: { num: 'variables.number' } })],
            inputMap: { number: 'variables.number' },
        },
        {
            case: 'one entry per top-level variable, however many sub-paths or nodes read it',
            selected: [
                makeNode('a', NodeType.TASK, {
                    input_map: {
                        id: 'variables.payload.order.id',
                        total: 'variables.payload.total',
                        x: 'variables.baz',
                    },
                }),
                makeNode('b', NodeType.TASK, { input_map: { alias: 'variables.baz' } }),
            ],
            inputMap: { payload: 'variables.payload', baz: 'variables.baz' },
        },
        {
            case: 'without a variable the selection writes itself',
            initialState: { number: 0, external: '' },
            selected: [
                makeNode('a', NodeType.TASK, {
                    input_map: { num: 'variables.number' },
                    output_variable_path: 'variables.result',
                }),
                makeNode('b', NodeType.TASK, { input_map: { res: 'variables.result', ext: 'variables.external' } }),
            ],
            inputMap: { number: 'variables.number', external: 'variables.external' },
        },
        {
            case: 'with a variable the selection writes when the Start declares it',
            initialState: { counter: 0 },
            selected: [
                makeNode('a', NodeType.TASK, {
                    input_map: { c: 'variables.counter' },
                    output_variable_path: 'variables.counter',
                }),
            ],
            inputMap: { counter: 'variables.counter' },
        },
        {
            case: 'with a variable the selection writes when the Start declares it under `variables`',
            initialState: { variables: { counter: 0 } },
            selected: [
                makeNode('a', NodeType.TASK, {
                    input_map: { c: 'variables.counter' },
                    output_variable_path: 'variables.counter',
                }),
            ],
            inputMap: { counter: 'variables.counter' },
        },
        {
            case: 'with a variable the selection writes when a node left in the parent writes it too',
            selected: [
                makeNode('a', NodeType.TASK, {
                    input_map: { r: 'variables.result' },
                    output_variable_path: 'variables.result',
                }),
            ],
            leftBehind: [makeNode('writer', NodeType.PYTHON, { output_variable_path: 'variables.result' })],
            inputMap: { result: 'variables.result' },
        },
        {
            case: 'with the variables a decision table expression and manipulation name',
            selected: [
                tableNode('table', NodeType.CLASSIFICATION_TABLE, {
                    condition_groups: [
                        conditionGroup({
                            expression: 'variables.count > 0 and variables.status',
                            manipulation: 'variables.result = variables.score + 1',
                        }),
                    ],
                }),
            ],
            inputMap: {
                count: 'variables.count',
                status: 'variables.status',
                result: 'variables.result',
                score: 'variables.score',
            },
        },
        {
            case: 'with the root of each bare name in an expression, never a Python keyword or builtin',
            selected: [
                tableNode('table', NodeType.CLASSIFICATION_TABLE, {
                    condition_groups: [
                        conditionGroup({
                            expression: 'len(items) > 0 and True and trigger_payload.order.id and status',
                        }),
                    ],
                }),
            ],
            inputMap: {
                items: 'variables.items',
                trigger_payload: 'variables.trigger_payload',
                status: 'variables.status',
            },
        },
        {
            case: 'with the variables of decision table field expressions and manipulations',
            selected: [
                tableNode('table', NodeType.CLASSIFICATION_TABLE, {
                    condition_groups: [
                        conditionGroup({ field_expressions: { age: '> 18' }, field_manipulations: { total: '+ 1' } }),
                    ],
                }),
            ],
            inputMap: { age: 'variables.age', total: 'variables.total' },
        },
        {
            case: 'with the variables of the legacy pre and post input maps of a table',
            selected: [
                tableNode('table', NodeType.CLASSIFICATION_TABLE, {
                    pre_input_map: { local_id: 'variables.user_id' },
                    post_input_map: { local_score: 'variables.final_score' },
                }),
            ],
            inputMap: { user_id: 'variables.user_id', final_score: 'variables.final_score' },
        },
        {
            case: 'with the variables of the pre and post computation input maps of a table',
            selected: [
                tableNode('table', NodeType.CLASSIFICATION_TABLE, {
                    pre_computation: { code: '', input_map: { id: 'variables.user_id' }, output_variable_path: null },
                    post_computation: {
                        code: '',
                        input_map: { score: 'variables.final_score' },
                        output_variable_path: null,
                    },
                }),
            ],
            inputMap: { user_id: 'variables.user_id', final_score: 'variables.final_score' },
        },
        {
            case: 'without the variables the pre and post computations of a moved table write',
            selected: [
                tableNode('table', NodeType.CLASSIFICATION_TABLE, {
                    pre_computation: { code: '', input_map: {}, output_variable_path: 'variables.pre_result' },
                    post_computation: { code: '', input_map: {}, output_variable_path: 'variables.post_result' },
                    condition_groups: [
                        conditionGroup({
                            expression: 'variables.pre_result > 0 and variables.post_result > 0 and variables.external',
                        }),
                    ],
                }),
            ],
            inputMap: { external: 'variables.external' },
        },
    ])('gives the subgraph node an input map $case', ({ initialState, selected, leftBehind = [], inputMap }) => {
        const parentFlow: FlowModel = {
            nodes: [makeStartNode(initialState), ...selected, ...leftBehind],
            connections: [],
            storageFilePermissions: [],
        };

        const { parentModel } = extractToSubflow(
            parentFlow,
            new Set(selected.map((node) => node.id)),
            'sg-1',
            42,
            1,
            NO_ROWS
        );

        expect(subGraphNodeOf(parentModel).input_map).toEqual(inputMap);
    });
});
