import { NodeType } from '@shared/models';

import { GraphDto } from '../../../features/flows/models/graph.model';
import { AgentNode, AgentNodeTaskUi } from '../../core/models/agent-node.model';
import { ConnectionModel } from '../../core/models/connection.model';
import { FlowModel } from '../../core/models/flow.model';
import { AgentNodeModel, NodeModel } from '../../core/models/node.model';
import { mapAgentNodeToModel } from '../load/nodes/agent-node.mapper';
import { clearStaleIds } from './clear-stale-ids';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from './diff';
import { patchFlowStateWithBackendIds } from './patch';
import { buildBulkSavePayload } from './payload';

function node(id: string, backendId: number | null): NodeModel {
    return { id, backendId } as unknown as NodeModel;
}

function connection(id: string, edgeBackendId: number | null): ConnectionModel {
    return {
        id,
        sourceNodeId: 'a',
        targetNodeId: 'b',
        data: edgeBackendId == null ? null : { id: edgeBackendId },
    } as unknown as ConnectionModel;
}

function task(tempId: string, id?: number, contextRefs: AgentNodeTaskUi['contextRefs'] = []): AgentNodeTaskUi {
    return { id, tempId, name: tempId, instructions: '', output_schema: {}, contextRefs };
}

function agentNode(id: string, backendId: number | null, tasks: AgentNodeTaskUi[]): AgentNodeModel {
    return { id, backendId, type: NodeType.AGENT, data: { tasks } } as unknown as AgentNodeModel;
}

function tasksOf(flow: FlowModel, nodeId: string): AgentNodeTaskUi[] {
    return (flow.nodes.find((n) => n.id === nodeId) as AgentNodeModel).data.tasks;
}

describe('clearStaleIds', () => {
    it('clears the backend ids undo brought back that the baseline no longer has, keeping the node uuid', () => {
        const previous: FlowModel = {
            nodes: [node('keep-uuid', 5)],
            connections: [connection('c-keep', 10)],
            storageFilePermissions: [],
        };
        const current: FlowModel = {
            nodes: [
                node('keep-uuid', 5),
                { ...node('resurrected-uuid', 3), nodeUuid: 'stable-node-uuid' },
                agentNode('agent', 4, [task('t-a', 20), task('t-b', 21, [{ id: 20 }])]),
            ],
            connections: [connection('c-keep', 10), connection('c-orphan', 7)],
            storageFilePermissions: [],
        };

        const result = clearStaleIds(previous, current);

        const resurrected = result.nodes.find((n) => n.id === 'resurrected-uuid')!;
        expect(result.nodes.find((n) => n.id === 'keep-uuid')!.backendId).toBe(5);
        expect(resurrected.backendId).toBeNull();
        expect(resurrected.nodeUuid).toBe('stable-node-uuid');
        expect(result.connections.find((c) => c.id === 'c-keep')!.data?.id).toBe(10);
        expect(result.connections.find((c) => c.id === 'c-orphan')!.data).toBeNull();
        // A restored agent node loses every task id, and links between its tasks move to tempIds.
        expect(result.nodes.find((n) => n.id === 'agent')!.backendId).toBeNull();
        expect(tasksOf(result, 'agent').map((t) => t.id)).toEqual([undefined, undefined]);
        expect(tasksOf(result, 'agent')[1].contextRefs).toEqual([{ tempId: 't-a' }]);
    });

    describe('agent tasks', () => {
        it('drops the id of a task restored by undo and points sibling context links at its tempId', () => {
            const previous: FlowModel = {
                nodes: [agentNode('n', 1, [task('t-a', 12)])],
                connections: [],
                storageFilePermissions: [],
            };
            const current: FlowModel = {
                nodes: [
                    agentNode('n', 1, [
                        task('t-a', 12),
                        task('t-b', 13),
                        task('t-c', undefined, [{ id: 13 }, { id: 12 }]),
                    ]),
                ],
                connections: [],
                storageFilePermissions: [],
            };

            const tasks = tasksOf(clearStaleIds(previous, current), 'n');

            expect(tasks[0].id).toBe(12);
            expect(tasks[1].id).toBeUndefined();
            expect(tasks[1].tempId).toBe('t-b');
            expect(tasks[2].contextRefs).toEqual([{ tempId: 't-b' }, { id: 12 }]);
        });

        it('treats an agent node without a backendId as having no saved tasks', () => {
            const previous: FlowModel = {
                nodes: [agentNode('other', 1, [task('t-x', 30)])],
                connections: [],
                storageFilePermissions: [],
            };
            const current: FlowModel = {
                nodes: [agentNode('n', null, [task('t-a', 30)])],
                connections: [],
                storageFilePermissions: [],
            };

            expect(tasksOf(clearStaleIds(previous, current), 'n')[0].id).toBeUndefined();
        });
    });

    describe('save round trip after undo restored a deleted task', () => {
        const savedAgent: AgentNode = {
            created_at: '2026-01-01T00:00:00Z',
            created_by: null,
            last_edited_by: null,
            last_edited_at: null,
            id: 50,
            uuid: null,
            metadata: {},
            node_number: 1,
            node_name: 'Agent #1',
            input_map: {},
            output_variable_path: null,
            agent_definition: 3,
            surface_list: [],
            inline_surface: null,
            tasks: [{ id: 500, name: 'A', order: 0, instructions: 'a', output_schema: {}, context_tasks: [] }],
        };
        // The deletion of task B (id 501) was saved; undo then brought B back with its old id.
        const loaded = mapAgentNodeToModel(savedAgent);
        const taskA = loaded.data.tasks[0];
        const baseline: FlowModel = { nodes: [loaded], connections: [], storageFilePermissions: [] };
        const restoredTasks: AgentNodeTaskUi[] = [
            taskA,
            { ...task('t-b', 501), name: 'B' },
            { ...task('t-c', undefined, [{ id: 501 }]), name: 'C' },
        ];
        const canvas: FlowModel = {
            nodes: [{ ...loaded, data: { ...loaded.data, tasks: restoredTasks } }],
            connections: [],
            storageFilePermissions: [],
        };
        const response = {
            agent_node_list: [
                {
                    ...savedAgent,
                    tasks: [
                        savedAgent.tasks[0],
                        { id: 600, name: 'B', order: 1, instructions: '', output_schema: {}, context_tasks: [] },
                        { id: 601, name: 'C', order: 2, instructions: '', output_schema: {}, context_tasks: [600] },
                    ],
                },
            ],
        } as unknown as GraphDto;

        it('sends the restored task as new, takes the server id into the baseline and then finds nothing stale', () => {
            const cleaned = clearStaleIds(baseline, canvas);
            const nodeDiff = getNodeDiff(baseline, cleaned);
            const idMap = buildUuidToBackendIdMap(cleaned.nodes);
            const connectionDiff = getConnectionDiff(baseline, cleaned, idMap);

            const payload = buildBulkSavePayload(1, nodeDiff, connectionDiff, cleaned, idMap, 1, baseline);
            const sentTasks = (payload['agent_node_list'] as { tasks: Record<string, unknown>[] }[])[0].tasks;
            expect(sentTasks[1]['id']).toBeUndefined();
            expect(sentTasks[1]['temp_id']).toBe('t-b');
            expect(sentTasks[2]['context_task_ids']).toEqual([]);
            expect(sentTasks[2]['context_task_temp_ids']).toEqual(['t-b']);

            const newBaseline = patchFlowStateWithBackendIds(cleaned, baseline, nodeDiff, response);
            const patchedTasks = tasksOf(newBaseline, loaded.id);
            expect(patchedTasks.map((t) => t.id)).toEqual([500, 600, 601]);
            expect(patchedTasks[2].contextRefs).toEqual([{ id: 600 }]);

            const resaved = tasksOf(clearStaleIds(newBaseline, newBaseline), loaded.id);
            expect(resaved.map((t) => t.id)).toEqual([500, 600, 601]);
        });
    });
});
