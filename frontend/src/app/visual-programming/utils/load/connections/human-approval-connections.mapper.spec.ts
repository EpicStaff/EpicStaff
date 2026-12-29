import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { GraphContentDto, GraphDto } from '../../../../features/flows/models/graph.model';
import { generatePortsForNode } from '../../../core/helpers/helpers';
import { FlowModel } from '../../../core/models/flow.model';
import { HumanApprovalNodeModel, NodeModel } from '../../../core/models/node.model';
import { CustomPortId } from '../../../core/models/port.model';
import { FlowService } from '../../../services/flow.service';
import { createFlowConnection } from '../../connection.factory';
import { getInputPortRole } from '../../node-port-roles';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from '../../save/diff';
import { patchFlowStateWithBackendIds, patchLiveFlowWithBackendIds } from '../../save/patch';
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
        1,
        previous
    );
}

/** `loaded` as it was before the node with `backendId` and its outgoing connections were added. */
function withoutNode(loaded: FlowModel, backendId: number): FlowModel {
    const node = byBackendId(loaded, backendId);
    return {
        nodes: loaded.nodes.filter((other) => other.id !== node.id),
        connections: loaded.connections.filter((connection) => connection.sourceNodeId !== node.id),
        storageFilePermissions: loaded.storageFilePermissions,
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

    it.each([
        ['Boolean', humanApproval, { approved_next_node_id: PAY_OUT_ID, rejected_next_node_id: TELL_CUSTOMER_ID }],
        [
            'Text',
            {
                ...humanApproval,
                response_type: 'text',
                choices: [],
                allow_multiple_choices: false,
                approved_next_node_id: null,
                rejected_next_node_id: null,
                answered_next_node_id: PAY_OUT_ID,
            },
            { answered_next_node_id: PAY_OUT_ID },
        ],
    ])('saves the loaded connections of a %s node back as the same routes, not as edges', (_form, row, routes) => {
        const loaded = mapGraphDtoToFlowModel({ ...graph, human_approval_node_list: [row] } as unknown as GraphDto);
        const current = asUnsaved(loaded, [HUMAN_ID]);

        const payload = savePayload(withoutNode(loaded, HUMAN_ID), current);

        expect(payload['human_approval_node_list']).toEqual([expect.objectContaining(routes)]);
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

    it('drops the Approved and Rejected connections when the form becomes Text, and saves its Answered route', () => {
        const loaded = mapGraphDtoToFlowModel(graph);
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow(loaded);
        const human = byBackendId(loaded, HUMAN_ID) as HumanApprovalNodeModel;
        const textData = {
            ...human.data,
            response_type: 'text',
            choices: [],
            allow_multiple_choices: false,
        } as HumanApprovalNodeModel['data'];
        // The node as its panel hands it back: the new form, drawn with the ports of that form.
        const ports = generatePortsForNode(human.id, NodeType.HUMAN_APPROVAL, textData);

        flowService.updateNode({ ...human, data: textData, ports } as NodeModel);

        expect(flowService.connections().filter((connection) => connection.sourceNodeId === human.id)).toEqual([]);

        const outputs = ports.filter((port) => port.port_type === 'output');
        // Text has one outcome, Answered.
        expect(outputs).toHaveLength(1);
        const payOut = byBackendId(loaded, PAY_OUT_ID);
        flowService.addConnection(
            createFlowConnection(
                human.id,
                payOut.id,
                outputs[0].id as CustomPortId,
                `${payOut.id}_${getInputPortRole(payOut.type)}` as CustomPortId
            )
        );

        const payload = savePayload(loaded, flowService.getFlowState());

        const [saved] = payload['human_approval_node_list'] as Record<string, unknown>[];
        expect(saved).toEqual(
            expect.objectContaining({ id: HUMAN_ID, response_type: 'text', answered_next_node_id: PAY_OUT_ID })
        );
        expect(saved['approved_next_node_id'] ?? null).toBeNull();
        expect(saved['rejected_next_node_id'] ?? null).toBeNull();
    });
});

describe('Human approval node active approvers', () => {
    /** `flow` with `data` put over the data of its Human approval node. */
    function withHumanData(flow: FlowModel, data: Record<string, unknown>): FlowModel {
        return {
            ...flow,
            nodes: flow.nodes.map((node) =>
                node.backendId === HUMAN_ID
                    ? ({ ...node, data: { ...(node as HumanApprovalNodeModel).data, ...data } } as NodeModel)
                    : node
            ),
        };
    }

    it('is no change to save on its own, and is not sent with another change', () => {
        const loaded = withHumanData(mapGraphDtoToFlowModel(graph), { has_active_approvers: true });
        const approversLeft = withHumanData(loaded, { has_active_approvers: false });

        expect(savePayload(loaded, approversLeft)['human_approval_node_list']).toEqual([]);

        const edited = withHumanData(approversLeft, { message: 'Refund it?' });
        const [saved] = savePayload(loaded, edited)['human_approval_node_list'] as Record<string, unknown>[];
        expect(saved['message']).toBe('Refund it?');
        expect(saved).not.toHaveProperty('has_active_approvers');
    });

    /**
     * What the node says about its approvers in the saved baseline and on the canvas, once a save of `sent` is
     * answered with "member 7 is not active". `live` is the canvas at that moment.
     */
    function afterSave(previous: FlowModel, sent: FlowModel, live: FlowModel = sent): unknown[] {
        const response = {
            ...graph,
            human_approval_node_list: [{ ...humanApproval, has_active_approvers: false }],
        } as unknown as GraphDto;
        const nodeDiff = getNodeDiff(previous, sent);
        const baseline = patchFlowStateWithBackendIds(sent, previous, nodeDiff, response);
        const canvas = patchLiveFlowWithBackendIds(live, baseline, previous, nodeDiff, response);
        return [baseline, canvas].map(
            (flow) => (byBackendId(flow, HUMAN_ID) as HumanApprovalNodeModel).data.has_active_approvers
        );
    }

    it('is taken from the save response for a node the save created', () => {
        const loaded = mapGraphDtoToFlowModel(graph);

        expect(afterSave(withoutNode(loaded, HUMAN_ID), asUnsaved(loaded, [HUMAN_ID]))).toEqual([false, false]);
    });

    it('is taken from the save response for a node that was not part of the save', () => {
        const loaded = withHumanData(mapGraphDtoToFlowModel(graph), { has_active_approvers: true });
        const sent = {
            ...loaded,
            nodes: loaded.nodes.map((node) =>
                node.backendId === PAY_OUT_ID ? { ...node, node_name: 'Pay out now' } : node
            ),
        };

        expect(afterSave(loaded, sent)).toEqual([false, false]);
    });

    it('stays unknown on the canvas when the approvers changed while the save was running', () => {
        const sent = withHumanData(mapGraphDtoToFlowModel(graph), { has_active_approvers: true });
        const live = withHumanData(sent, { approver_user_ids: [8], has_active_approvers: undefined });

        expect(afterSave(sent, sent, live)).toEqual([false, undefined]);
    });
});
