import { SurfacePythonTool } from '../../../features/agent-definitions/models/surface.model';
import { GraphDto } from '../../../features/flows/models/graph.model';
import { FlowModel } from '../../core/models/flow.model';
import { TaskNodeModel } from '../../core/models/node.model';
import { InlineSurface, TaskNode } from '../../core/models/task-node.model';
import { mapTaskNodeToModel } from '../load/nodes/task-node.mapper';
import { getNodeDiff } from './diff';
import { patchFlowStateWithBackendIds, patchLiveFlowWithBackendIds } from './patch';

/**
 * A connection added to a node's local surface has no id until the save response gives it one. The editor must pick
 * that id up, on the sent baseline and on the live canvas, or the next save would delete the connection and create it
 * again under a new id.
 */

const TOOL = 4;

function connection(fields: Partial<SurfacePythonTool>): SurfacePythonTool {
    return { python_tool: TOOL, mode: 'allow', name: '', description: '', settings: {}, ...fields };
}

function surface(...connections: SurfacePythonTool[]): InlineSurface {
    return { instructions: '', python_tools: connections, mcp_tools: [], storage_items: [], knowledge: [] };
}

const PRODUCTION = connection({ id: 70, name: 'production', settings: { db_uri: 'epicstaff_secret(prod_db)' } });

const SAVED_TASK = {
    id: 60,
    node_number: 1,
    node_name: 'Task',
    metadata: {},
    input_map: {},
    output_variable_path: null,
    instructions: 'Do it',
    output_schema: {},
    remember_output: false,
    agent_definition: 3,
    surface_list: [],
    inline_surface: surface(PRODUCTION),
} as unknown as TaskNode;

function responseWith(...connections: SurfacePythonTool[]): GraphDto {
    return {
        agent_node_list: [],
        task_node_list: [{ ...SAVED_TASK, inline_surface: surface(...connections) }],
    } as unknown as GraphDto;
}

function withConnections(node: TaskNodeModel, ...connections: SurfacePythonTool[]): TaskNodeModel {
    return { ...node, data: { ...node.data, inline_surface: surface(...connections) } };
}

function connectionIds(flow: FlowModel): (number | undefined)[] {
    return ((flow.nodes[0] as TaskNodeModel).data.inline_surface?.python_tools ?? []).map((row) => row.id);
}

describe('inline-surface connection ids after a save', () => {
    const task = mapTaskNodeToModel(SAVED_TASK);
    const previous: FlowModel = { nodes: [task], connections: [] };

    function savedFlows(sentConnections: SurfacePythonTool[], response: GraphDto, live?: FlowModel) {
        const sent: FlowModel = { nodes: [withConnections(task, ...sentConnections)], connections: [] };
        const nodeDiff = getNodeDiff(previous, sent);
        const sentPatched = patchFlowStateWithBackendIds(sent, previous, nodeDiff, response);
        const livePatched = patchLiveFlowWithBackendIds(live ?? sent, sentPatched, previous, nodeDiff, response);
        return { sentPatched, livePatched };
    }

    it('gives a new connection the id the server saved it under', () => {
        const staging = connection({ name: 'staging', settings: { db_uri: 'postgres://staging' } });

        const { sentPatched, livePatched } = savedFlows(
            [PRODUCTION, staging],
            responseWith(PRODUCTION, { ...staging, id: 71 })
        );

        expect(connectionIds(sentPatched)).toEqual([70, 71]);
        expect(connectionIds(livePatched)).toEqual([70, 71]);
    });

    it('matches several new connections of one tool by content, whatever order the response lists them in', () => {
        const staging = connection({ name: 'staging' });
        const testing = connection({ name: 'testing' });

        const { sentPatched } = savedFlows(
            [PRODUCTION, staging, testing],
            responseWith({ ...testing, id: 72 }, PRODUCTION, { ...staging, id: 71 })
        );

        expect(connectionIds(sentPatched)).toEqual([70, 71, 72]);
    });

    it('leaves a connection edited on the live canvas while the save was in flight without an id', () => {
        const staging = connection({ name: 'staging' });
        const live: FlowModel = {
            nodes: [withConnections(task, PRODUCTION, connection({ name: 'staging renamed' }))],
            connections: [],
        };

        const { livePatched } = savedFlows(
            [PRODUCTION, staging],
            responseWith(PRODUCTION, { ...staging, id: 71 }),
            live
        );

        expect(connectionIds(livePatched)).toEqual([70, undefined]);
    });
});
