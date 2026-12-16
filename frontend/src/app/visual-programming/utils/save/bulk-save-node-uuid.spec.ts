import { GraphDto } from '../../../features/flows/models/graph.model';
import { FlowModel } from '../../core/models/flow.model';
import { NodeModel } from '../../core/models/node.model';
import { buildFlowModelFromGraphDto } from '../load/build-flow-model-from-graph-dto';
import { liveGraph } from '../testing/live-graph.fixture';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from './diff';
import { buildBulkSavePayload } from './payload';

const graph: GraphDto = { ...liveGraph };
const loadedFlow = buildFlowModelFromGraphDto(graph, [{ id: 99 }]);
const emptyFlow: FlowModel = { nodes: [], connections: [], storageFilePermissions: [] };

function bulkSavePayload(previous: FlowModel, current: FlowModel): Record<string, unknown>[] {
    const idMap = buildUuidToBackendIdMap(current.nodes);
    const payload = buildBulkSavePayload(
        graph.id,
        getNodeDiff(previous, current),
        getConnectionDiff(previous, current, idMap),
        current,
        idMap,
        graph.save_version,
        previous
    );
    return Object.entries(payload)
        .filter(([key]) => key.endsWith('_list') && key !== 'edge_list')
        .flatMap(([, items]) => items as Record<string, unknown>[]);
}

function withNodes(flow: FlowModel, mapNode: (node: NodeModel) => NodeModel): FlowModel {
    return { ...flow, nodes: flow.nodes.map(mapNode) };
}

describe('node uuid in the bulk-save payload', () => {
    it('sends the canvas uuid of created nodes only, and does not count a uuid change as an edit', () => {
        const created = bulkSavePayload(emptyFlow, loadedFlow);
        const nodeById = new Map(loadedFlow.nodes.map((node) => [node.id, node]));
        expect(created).toHaveLength(loadedFlow.nodes.length);
        for (const item of created) {
            const node = nodeById.get(item['temp_id'] as string)!;
            expect(node.nodeUuid).toEqual(expect.any(String));
            expect(item['uuid']).toBe(node.nodeUuid);
        }

        const movedFlow = withNodes(loadedFlow, (node) => ({
            ...node,
            position: { x: node.position.x + 10, y: node.position.y },
        }));
        const updated = bulkSavePayload(loadedFlow, movedFlow);
        expect(updated).toHaveLength(loadedFlow.nodes.length);
        expect(updated.filter((item) => 'uuid' in item)).toEqual([]);

        const otherUuidFlow = withNodes(loadedFlow, (node) => ({ ...node, nodeUuid: `${node.nodeUuid}-other` }));
        const changes = Object.values(getNodeDiff(loadedFlow, otherUuidFlow)).flatMap((diff) => [
            ...diff.toCreate,
            ...diff.toUpdate,
            ...diff.toDelete,
        ]);
        expect(changes).toEqual([]);
    });
});
