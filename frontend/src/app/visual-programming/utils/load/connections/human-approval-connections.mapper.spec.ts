import { GraphContentDto, GraphDto } from '../../../../features/flows/models/graph.model';
import { FlowModel } from '../../../core/models/flow.model';
import { NodeModel } from '../../../core/models/node.model';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from '../../save/diff';
import { buildBulkSavePayload } from '../../save/payload';
import { LIVE_AUTHORSHIP, livePython } from '../../testing/live-graph.fixture';
import { buildImportedFlowModel } from '../build-flow-model-from-graph-dto';
import { mapGraphDtoToFlowModel } from '../map-graph-dto-to-flow-model';

const PAY_OUT_ID = 101;
const TELL_CUSTOMER_ID = 102;
const HUMAN_ID = 103;

const payOut = {
    ...livePython,
    id: PAY_OUT_ID,
    uuid: '00000000-0000-4000-8000-000000000101',
    node_name: 'Pay out',
    node_number: 1,
};
const tellCustomer = {
    ...livePython,
    id: TELL_CUSTOMER_ID,
    uuid: '00000000-0000-4000-8000-000000000102',
    node_name: 'Tell the customer',
    node_number: 2,
};
const humanApproval = {
    ...LIVE_AUTHORSHIP,
    id: HUMAN_ID,
    uuid: '00000000-0000-4000-8000-000000000103',
    graph: 1,
    node_number: 3,
    node_name: 'Refund approval',
    created_at: '2026-01-01T00:00:00Z',
    metadata: {},
    input_map: {},
    output_variable_path: 'variables.approval',
    message: 'Approve the refund?',
    approver_user_ids: [7],
    timeout_enabled: false,
    timeout_seconds: null,
    approved_next_node_id: PAY_OUT_ID,
    rejected_next_node_id: TELL_CUSTOMER_ID,
    timeout_next_node_id: null,
};

/** The graph GET of a flow whose Human approval node routes Approved and Rejected to two nodes. */
const graph = {
    id: 1,
    uuid: 'graph-uuid',
    name: 'Refunds',
    description: '',
    save_version: 1,
    python_node_list: [payOut, tellCustomer],
    human_approval_node_list: [humanApproval],
    edge_list: [],
} as unknown as GraphDto;

function byBackendId(flow: FlowModel, backendId: number): NodeModel {
    const node = flow.nodes.find((candidate) => candidate.backendId === backendId);
    expect(node, `node ${backendId} on the canvas`).toBeDefined();
    return node!;
}

/** The save payload of `current` against `previous`, as the editor builds it. */
function savePayload(previous: FlowModel, current: FlowModel): Record<string, unknown> {
    const idMap = buildUuidToBackendIdMap(current.nodes);
    return buildBulkSavePayload(
        1,
        getNodeDiff(previous, current),
        getConnectionDiff(previous, current, idMap),
        current,
        idMap,
        1
    );
}

/** `loaded` as it was before the node with `backendId` and its outgoing connections were added. */
function withoutNode(loaded: FlowModel, backendId: number): FlowModel {
    const node = byBackendId(loaded, backendId);
    return {
        nodes: loaded.nodes.filter((other) => other.id !== node.id),
        connections: loaded.connections.filter((connection) => connection.sourceNodeId !== node.id),
    };
}

/** `loaded` with the nodes of `backendIds` not saved yet. */
function asUnsaved(loaded: FlowModel, backendIds: number[]): FlowModel {
    return {
        ...loaded,
        nodes: loaded.nodes.map((node) =>
            backendIds.includes(node.backendId as number) ? ({ ...node, backendId: null } as NodeModel) : node
        ),
    };
}

describe('Human approval node routes', () => {
    it('draws one connection per stored route when the flow loads', () => {
        const loaded = mapGraphDtoToFlowModel(graph);

        const human = byBackendId(loaded, HUMAN_ID);
        const targets = loaded.connections
            .filter((connection) => connection.sourceNodeId === human.id)
            .map((connection) => loaded.nodes.find((node) => node.id === connection.targetNodeId)?.backendId)
            .sort();
        expect(targets).toEqual([PAY_OUT_ID, TELL_CUSTOMER_ID]);
    });

    it('saves the loaded connections back as the same routes, not as edges', () => {
        const loaded = mapGraphDtoToFlowModel(graph);
        const current = asUnsaved(loaded, [HUMAN_ID]);

        const payload = savePayload(withoutNode(loaded, HUMAN_ID), current);

        expect(payload['human_approval_node_list']).toEqual([
            expect.objectContaining({
                approved_next_node_id: PAY_OUT_ID,
                rejected_next_node_id: TELL_CUSTOMER_ID,
            }),
        ]);
        expect(payload['edge_list']).toEqual([]);
    });

    it('draws only the routes whose target came with an imported Human approval node', () => {
        const content = {
            python_node_list: [payOut],
            human_approval_node_list: [{ ...humanApproval, rejected_next_node_id: null }],
            edge_list: [],
        } as unknown as GraphContentDto;

        const imported = buildImportedFlowModel(content, 1);

        const human = byBackendId(imported, HUMAN_ID);
        const target = byBackendId(imported, PAY_OUT_ID);
        expect(imported.connections).toEqual([
            expect.objectContaining({
                sourceNodeId: human.id,
                sourcePortId: `${human.id}_human-approval-approved`,
                targetNodeId: target.id,
            }),
        ]);
    });

    it('names a route to a node saved in the same request by its temp id', () => {
        const loaded = mapGraphDtoToFlowModel(graph);
        const payOutNodeId = byBackendId(loaded, PAY_OUT_ID).id;
        const previous = withoutNode(withoutNode(loaded, HUMAN_ID), PAY_OUT_ID);
        const current = asUnsaved(loaded, [HUMAN_ID, PAY_OUT_ID]);

        const payload = savePayload(previous, current);

        const [saved] = payload['human_approval_node_list'] as Record<string, unknown>[];
        expect(saved['approved_next_node_temp_id']).toBe(payOutNodeId);
        expect(saved['approved_next_node_id'] ?? null).toBeNull();
        expect(saved['rejected_next_node_id']).toBe(TELL_CUSTOMER_ID);
        expect(payload['edge_list']).toEqual([]);
    });
});
