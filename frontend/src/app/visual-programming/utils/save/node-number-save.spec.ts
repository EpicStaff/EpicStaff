import { GraphDto } from '../../../features/flows/models/graph.model';
import { FlowModel } from '../../core/models/flow.model';
import { NodeModel } from '../../core/models/node.model';
import { buildFlowModelFromGraphDto } from '../load/build-flow-model-from-graph-dto';
import { mapPythonNodeToModel } from '../load/nodes/python-node.mapper';
import { LIVE_NODE_ID, liveGraph, livePython } from '../testing/live-graph.fixture';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from './diff';
import { patchFlowStateWithBackendIds, patchLiveFlowWithBackendIds } from './patch';
import { buildBulkSavePayload } from './payload';

/**
 * Node numbers on the save path: a new node sends the number the canvas shows as a hint, and
 * takes whatever number the server gave it from the response.
 */

const emptyFlow: FlowModel = { nodes: [], connections: [], storageFilePermissions: [] };

function flowOf(...nodes: NodeModel[]): FlowModel {
    return { nodes, connections: [], storageFilePermissions: [] };
}

function payloadOf(previous: FlowModel, current: FlowModel): Record<string, unknown> {
    const idMap = buildUuidToBackendIdMap(current.nodes);
    return buildBulkSavePayload(
        1,
        getNodeDiff(previous, current),
        getConnectionDiff(previous, current, idMap),
        current,
        idMap,
        1,
        previous
    );
}

function itemsOf(payload: Record<string, unknown>, list: string): Record<string, unknown>[] {
    return payload[list] as Record<string, unknown>[];
}

/** Every node of `liveGraph`, as the canvas would hold it before its first save. */
const unsavedLiveFlow: FlowModel = (() => {
    const loaded = buildFlowModelFromGraphDto(liveGraph, [{ id: 99 }]);
    return { ...loaded, nodes: loaded.nodes.map((node) => ({ ...node, backendId: null })) };
})();

/** The canvas node of `liveGraph` whose row is `backendId`. */
function unsavedLiveNode(backendId: number): NodeModel {
    const loaded = buildFlowModelFromGraphDto(liveGraph, [{ id: 99 }]);
    const index = loaded.nodes.findIndex((node) => node.backendId === backendId);
    return unsavedLiveFlow.nodes[index];
}

const NUMBERED_LISTS: [string, number, number][] = [
    ['python_node_list', LIVE_NODE_ID.python, 1],
    ['task_node_list', LIVE_NODE_ID.task, 2],
    ['agent_node_list', LIVE_NODE_ID.agent, 3],
    ['file_extractor_node_list', LIVE_NODE_ID.fileExtractor, 4],
    ['audio_transcription_node_list', LIVE_NODE_ID.audio, 5],
    ['subgraph_node_list', LIVE_NODE_ID.subgraph, 6],
    ['webhook_trigger_node_list', LIVE_NODE_ID.webhook, 7],
    ['telegram_trigger_node_list', LIVE_NODE_ID.telegram, 8],
    ['schedule_trigger_node_list', LIVE_NODE_ID.schedule, 9],
    ['decision_table_node_list', LIVE_NODE_ID.decisionTable, 10],
    ['classification_decision_table_node_list', LIVE_NODE_ID.classificationTable, 11],
    ['knowledge_node_list', LIVE_NODE_ID.knowledge, 12],
    ['key_value_node_list', LIVE_NODE_ID.keyValue, 13],
    ['human_approval_node_list', LIVE_NODE_ID.humanApproval, 14],
];

describe('node numbers on the save path', () => {
    it('sends each new numbered node its shown number as a hint, none for start, end and notes, none in metadata', () => {
        const payload = payloadOf(emptyFlow, unsavedLiveFlow);
        // The server numbers none of these; a number on the canvas node must not reach it.
        const numberedEverywhere = payloadOf(emptyFlow, {
            ...unsavedLiveFlow,
            nodes: unsavedLiveFlow.nodes.map((node) => ({ ...node, nodeNumber: 50 })),
        });

        expect(
            NUMBERED_LISTS.map(([list]) => [list, itemsOf(payload, list).map((item) => item['node_number_hint'])])
        ).toEqual(NUMBERED_LISTS.map(([list, , hint]) => [list, [hint]]));
        for (const list of ['start_node_list', 'end_node_list', 'graph_note_list']) {
            const items = itemsOf(numberedEverywhere, list);
            expect(items).toHaveLength(1);
            expect(items[0]).not.toHaveProperty('node_number_hint');
        }
        const nodeItems = Object.entries(payload)
            .filter(([key]) => key.endsWith('_list') && key !== 'edge_list')
            .flatMap(([, items]) => items as Record<string, unknown>[]);
        // One row per node of the fixture.
        expect(nodeItems.length).toBe(Object.keys(LIVE_NODE_ID).length);
        for (const item of nodeItems) {
            expect(item['metadata']).not.toHaveProperty('nodeNumber');
        }
    });

    it('sends no hint for an updated node and does not save a node whose only change is its number', () => {
        const saved = mapPythonNodeToModel(livePython);

        const [renamed] = itemsOf(
            payloadOf(flowOf(saved), flowOf({ ...saved, node_name: 'Renamed' })),
            'python_node_list'
        );
        const renumbered = payloadOf(flowOf(saved), flowOf({ ...saved, nodeNumber: 9 }));

        expect(renamed).toEqual(expect.objectContaining({ id: livePython.id, node_name: 'Renamed' }));
        expect(renamed).not.toHaveProperty('node_number_hint');
        expect(itemsOf(renumbered, 'python_node_list')).toEqual([]);
    });

    it('gives each new node the number the server assigned in the sent and live flow, and keeps numbers of saved nodes', () => {
        for (const [list, backendId, serverNumber] of NUMBERED_LISTS) {
            const sent = flowOf({ ...unsavedLiveNode(backendId), nodeNumber: 100 });
            const nodeDiff = getNodeDiff(emptyFlow, sent);

            const sentPatched = patchFlowStateWithBackendIds(sent, emptyFlow, nodeDiff, liveGraph);
            const livePatched = patchLiveFlowWithBackendIds(sent, sentPatched, emptyFlow, nodeDiff, liveGraph);

            expect([list, sentPatched.nodes[0].backendId, sentPatched.nodes[0].nodeNumber]).toEqual([
                list,
                backendId,
                serverNumber,
            ]);
            expect([list, livePatched.nodes[0].backendId, livePatched.nodes[0].nodeNumber]).toEqual([
                list,
                backendId,
                serverNumber,
            ]);
        }

        const saved = { ...mapPythonNodeToModel(livePython), nodeNumber: 2 };
        const response = { python_node_list: [livePython] } as unknown as GraphDto;
        const patched = patchFlowStateWithBackendIds(
            flowOf(saved),
            flowOf(saved),
            getNodeDiff(flowOf(saved), flowOf(saved)),
            response
        );
        expect(patched.nodes[0].nodeNumber).toBe(2);
    });
});
