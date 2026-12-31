import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { ConnectionModel } from '../../core/models/connection.model';
import { FlowModel } from '../../core/models/flow.model';
import { EndNodeModel, NodeModel, StartNodeModel, SubGraphNodeModel } from '../../core/models/node.model';
import { CustomPortId } from '../../core/models/port.model';
import { FlowService } from '../../services/flow.service';
import { unpackSubflow } from './unpack-subflow';

/** Issues numbers after `last`, as the editor's counter would. */
function numbersAfter(last: number): () => number {
    let current = last;
    return () => ++current;
}

function makeNode(id: string, type: NodeType, overrides: Partial<NodeModel> = {}): NodeModel {
    return {
        id,
        backendId: null,
        nodeUuid: `node-uuid-${id}`,
        type,
        node_name: `node-${id}`,
        data: {} as NodeModel['data'],
        position: { x: 0, y: 0 },
        ports: null,
        input_map: {},
        output_variable_path: null,
        size: { width: 330, height: 60 },
        ...overrides,
    } as NodeModel;
}

function makeStartNode(id: string, overrides: Partial<StartNodeModel> = {}): StartNodeModel {
    return {
        id,
        backendId: null,
        nodeUuid: `node-uuid-${id}`,
        type: NodeType.START,
        node_name: '__start__',
        data: { initialState: {} },
        position: { x: -200, y: 0 },
        ports: null,
        input_map: {},
        output_variable_path: null,
        size: { width: 125, height: 60 },
        ...overrides,
    };
}

function makeEndNode(id: string, overrides: Partial<EndNodeModel> = {}): EndNodeModel {
    return {
        id,
        backendId: null,
        nodeUuid: `node-uuid-${id}`,
        type: NodeType.END,
        node_name: '__end__',
        data: { output_map: {} },
        position: { x: 500, y: 0 },
        ports: null,
        input_map: {},
        output_variable_path: null,
        size: { width: 125, height: 60 },
        ...overrides,
    };
}

function makeSubGraphNode(id: string, overrides: Partial<SubGraphNodeModel> = {}): SubGraphNodeModel {
    return {
        id,
        backendId: null,
        nodeUuid: `node-uuid-${id}`,
        type: NodeType.SUBGRAPH,
        node_name: 'My Subflow',
        data: { id: 42, uuid: 'abc', name: 'subflow', description: '' },
        separate_session: false,
        position: { x: 200, y: 0 },
        ports: null,
        input_map: {},
        output_variable_path: null,
        size: { width: 330, height: 60 },
        ...overrides,
    };
}

function makeConnection(
    sourceNodeId: string,
    targetNodeId: string,
    sourcePortRole: string,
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

/** The node named `name` in `flow`. */
function byName(flow: FlowModel, name: string): NodeModel {
    return flow.nodes.find((node) => node.node_name === name)!;
}

/** The flow's connections as [source name, target name] pairs. */
function connectionNames(flow: FlowModel): [string, string][] {
    const nameOf = (id: string) => flow.nodes.find((node) => node.id === id)?.node_name ?? id;
    return flow.connections.map((connection) => [nameOf(connection.sourceNodeId), nameOf(connection.targetNodeId)]);
}

describe('unpackSubflow', () => {
    it('replaces the subflow node with the subflow nodes, minus its Start and End, as new unsaved nodes', () => {
        const parentFlow: FlowModel = {
            nodes: [makeStartNode('parent-start'), makeSubGraphNode('sg-1')],
            connections: [],
            storageFilePermissions: [],
        };
        const taskA = makeNode('task-a', NodeType.TASK, { backendId: 123, position: { x: 100, y: 0 } });
        const taskB = makeNode('task-b', NodeType.TASK, { backendId: 456, position: { x: 300, y: 0 } });
        const subflowModel: FlowModel = {
            nodes: [makeStartNode('sub-start'), taskA, taskB, makeEndNode('sub-end')],
            connections: [],
            storageFilePermissions: [],
        };

        const result = unpackSubflow(parentFlow, 'sg-1', subflowModel, numbersAfter(0));

        expect(result.nodes.map((node) => node.node_name)).toEqual(['__start__', 'node-task-a', 'node-task-b']);
        expect(result.nodes[0].id).toBe('parent-start');
        for (const inlined of result.nodes.slice(1)) {
            expect(['task-a', 'task-b']).not.toContain(inlined.id);
            expect(inlined.backendId).toBeNull();
            expect([taskA.nodeUuid, taskB.nodeUuid]).not.toContain(inlined.nodeUuid);
            expect(inlined.ports!.length).toBeGreaterThan(0);
            expect(inlined.ports!.every((port) => port.id.startsWith(`${inlined.id}_`))).toBe(true);
        }
    });

    it('rewires edges into the subflow node to every entry node, keeps inner edges and drops edges out of it', () => {
        const parentFlow: FlowModel = {
            nodes: [
                makeNode('outside', NodeType.PYTHON),
                makeSubGraphNode('sg-1'),
                makeNode('downstream', NodeType.PYTHON),
            ],
            connections: [
                makeConnection('outside', 'sg-1', 'python-out', 'subgraph-in'),
                makeConnection('sg-1', 'downstream', 'subgraph-out', 'python-in'),
            ],
            storageFilePermissions: [],
        };
        const subflowModel: FlowModel = {
            nodes: [
                makeStartNode('sub-start'),
                makeNode('task-a', NodeType.TASK),
                makeNode('task-b', NodeType.TASK),
                makeNode('task-c', NodeType.PYTHON),
                makeEndNode('sub-end'),
            ],
            connections: [
                makeConnection('sub-start', 'task-a', 'start-start', 'task-in'),
                makeConnection('sub-start', 'task-b', 'start-start', 'task-in'),
                makeConnection('task-a', 'task-c', 'task-out', 'python-in'),
                makeConnection('task-c', 'sub-end', 'python-out', 'end-in'),
            ],
            storageFilePermissions: [],
        };

        const result = unpackSubflow(parentFlow, 'sg-1', subflowModel, numbersAfter(0));

        expect(connectionNames(result)).toEqual([
            ['node-task-a', 'node-task-c'],
            ['node-outside', 'node-task-a'],
            ['node-outside', 'node-task-b'],
        ]);
        for (const connection of result.connections) {
            expect(connection.targetPortId.startsWith(`${connection.targetNodeId}_`)).toBe(true);
        }
    });

    it('adds the subflow node inputs to its entry nodes, never over a key or a value they already map', () => {
        const subGraphNode = makeSubGraphNode('sg-1', {
            input_map: { parentKey: 'parentValue', sharedKey: 'fromParent', number: 'variables.number' },
        });
        const parentFlow: FlowModel = { nodes: [subGraphNode], connections: [], storageFilePermissions: [] };
        const subflowModel: FlowModel = {
            nodes: [
                makeStartNode('sub-start'),
                makeNode('entry', NodeType.TASK, {
                    input_map: { taskKey: 'taskValue', sharedKey: 'fromTask', num: 'variables.number' },
                }),
                makeNode('inner', NodeType.TASK),
            ],
            connections: [
                makeConnection('sub-start', 'entry', 'start-start', 'task-in'),
                makeConnection('entry', 'inner', 'task-out', 'task-in'),
            ],
            storageFilePermissions: [],
        };

        const result = unpackSubflow(parentFlow, 'sg-1', subflowModel, numbersAfter(0));

        expect(byName(result, 'node-entry').input_map).toEqual({
            taskKey: 'taskValue',
            sharedKey: 'fromTask',
            num: 'variables.number',
            parentKey: 'parentValue',
        });
        expect(byName(result, 'node-inner').input_map).toEqual({});
    });

    it('points parent decision table routes to the subflow node at the inlined entry node', () => {
        const cdtNode = makeNode('cdt-1', NodeType.CLASSIFICATION_TABLE, {
            node_name: 'CDT',
            data: {
                name: 'CDT',
                table: {
                    default_next_node: 'sg-1',
                    next_error_node: 'sg-1',
                    condition_groups: [
                        {
                            group_name: 'g1',
                            next_node: 'sg-1',
                            conditions: [],
                            expression: null,
                            manipulation: null,
                            group_type: 'simple',
                        },
                    ],
                },
            },
        });
        const parentFlow: FlowModel = {
            nodes: [cdtNode, makeSubGraphNode('sg-1')],
            connections: [],
            storageFilePermissions: [],
        };
        const subflowModel: FlowModel = {
            nodes: [makeStartNode('sub-start'), makeNode('task-a', NodeType.TASK)],
            connections: [makeConnection('sub-start', 'task-a', 'start-start', 'task-in')],
            storageFilePermissions: [],
        };

        const result = unpackSubflow(parentFlow, 'sg-1', subflowModel, numbersAfter(0));

        const entryId = byName(result, 'node-task-a').id;
        const table = (byName(result, 'CDT').data as Record<string, unknown>)['table'] as Record<string, unknown>;
        expect(table['default_next_node']).toBe(entryId);
        expect(table['next_error_node']).toBe(entryId);
        expect((table['condition_groups'] as Record<string, unknown>[])[0]['next_node']).toBe(entryId);
    });

    it('clears parent decision table routes to the subflow node when the subflow has no entry node', () => {
        const dtNode = makeNode('dt-1', NodeType.TABLE, {
            node_name: 'DT',
            data: { name: 'DT', table: { default_next_node: 'sg-1', next_error_node: null, condition_groups: [] } },
        });
        const parentFlow: FlowModel = {
            nodes: [dtNode, makeSubGraphNode('sg-1')],
            connections: [],
            storageFilePermissions: [],
        };
        const subflowModel: FlowModel = {
            nodes: [makeNode('task-a', NodeType.TASK)],
            connections: [],
            storageFilePermissions: [],
        };

        const result = unpackSubflow(parentFlow, 'sg-1', subflowModel, numbersAfter(0));

        const table = (byName(result, 'DT').data as Record<string, unknown>)['table'] as Record<string, unknown>;
        expect(table['default_next_node']).toBeNull();
    });

    it('throws when the subflow node is not in the parent flow', () => {
        const parentFlow: FlowModel = {
            nodes: [makeStartNode('parent-start')],
            connections: [],
            storageFilePermissions: [],
        };

        const emptySubflow: FlowModel = { nodes: [], connections: [], storageFilePermissions: [] };

        expect(() => unpackSubflow(parentFlow, 'nonexistent', emptySubflow, numbersAfter(0))).toThrow(
            'SubGraphNode with id "nonexistent" not found in parent flow'
        );
    });

    describe('names and numbers of the inlined nodes', () => {
        function unpackInto(parentNodes: NodeModel[], subflowNodes: NodeModel[]): NodeModel[] {
            const flowService = TestBed.inject(FlowService);
            const parentFlow: FlowModel = {
                nodes: [...parentNodes, makeSubGraphNode('sg-1')],
                connections: [],
                storageFilePermissions: [],
            };
            flowService.setFlow(parentFlow);
            const subflowModel: FlowModel = {
                nodes: [makeStartNode('sub-start'), ...subflowNodes],
                connections: [],
                storageFilePermissions: [],
            };

            const result = unpackSubflow(parentFlow, 'sg-1', subflowModel, () => flowService.getNextNodeNumber());

            const parentIds = new Set(parentNodes.map((node) => node.id));
            return result.nodes.filter((node) => !parentIds.has(node.id));
        }

        it('keeps each name, even one a parent node already has, and numbers the nodes after the canvas', () => {
            const parentTask = makeNode('parent-task', NodeType.TASK, { node_name: 'Fetch', nodeNumber: 5 });
            const innerTask = makeNode('inner-task', NodeType.TASK, { node_name: 'Fetch', nodeNumber: 1 });
            const innerPython = makeNode('inner-python', NodeType.PYTHON, { node_name: 'Parse', nodeNumber: 2 });

            const inlined = unpackInto([parentTask], [innerTask, innerPython]);

            expect(inlined.map((node) => [node.node_name, node.nodeNumber])).toEqual([
                ['Fetch', 6],
                ['Parse', 7],
            ]);
        });

        it('gives an inlined note no number and does not use one up', () => {
            const parentTask = makeNode('parent-task', NodeType.TASK, { nodeNumber: 5 });
            const innerNote = makeNode('inner-note', NodeType.NOTE, { node_name: 'Read me' });
            const innerTask = makeNode('inner-task', NodeType.TASK, { nodeNumber: 1 });

            const inlined = unpackInto([parentTask], [innerNote, innerTask]);

            expect(inlined.map((node) => node.nodeNumber)).toEqual([undefined, 6]);
        });
    });
});
