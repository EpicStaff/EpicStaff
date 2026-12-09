import { NodeType } from '@shared/models';

import { GraphDto } from '../../../features/flows/models/graph.model';
import { SubGraphNode } from '../../core/models/subgraph-node.model';
import { LIVE_NODE_ID, LIVE_NODE_UUID, liveGraph } from '../testing/live-graph.fixture';
import { buildFlowModelFromGraphDto } from './build-flow-model-from-graph-dto';

function subgraphNode(id: number, subgraph: number | null): SubGraphNode {
    return {
        id,
        uuid: `subgraph-node-uuid-${id}`,
        created_at: '2026-01-01T00:00:00Z',
        node_number: id,
        node_name: `Subflow #${id}`,
        graph: 1,
        subgraph,
        input_map: {},
        output_variable_path: null,
        metadata: {},
        created_by: null,
        last_edited_by: null,
        last_edited_at: null,
    };
}

function graph(overrides: Partial<GraphDto> = {}): GraphDto {
    return { id: 1, uuid: 'graph-uuid', name: 'Flow', description: '', save_version: 1, ...overrides } as GraphDto;
}

describe('buildFlowModelFromGraphDto', () => {
    it('adds a Start node with a new uuid on every load when the graph has none', () => {
        const [first, second] = [buildFlowModelFromGraphDto(graph(), []), buildFlowModelFromGraphDto(graph(), [])].map(
            (flow) => flow.nodes.filter((node) => node.type === NodeType.START)
        );

        expect(first).toHaveLength(1);
        expect(first[0].backendId).toBeNull();
        expect(first[0].nodeUuid).toEqual(expect.any(String));
        expect(first[0].nodeUuid).not.toBe(second[0].nodeUuid);
    });

    it('keeps the uuid the API returns for every node type', () => {
        const flow = buildFlowModelFromGraphDto(liveGraph, [{ id: 99 }]);
        const nodeUuidByBackendId = new Map(flow.nodes.map((node) => [node.backendId, node.nodeUuid]));

        expect(flow.nodes).toHaveLength(Object.keys(LIVE_NODE_ID).length);
        for (const [nodeKey, backendId] of Object.entries(LIVE_NODE_ID)) {
            expect(nodeUuidByBackendId.get(backendId)).toBe(LIVE_NODE_UUID[nodeKey as keyof typeof LIVE_NODE_UUID]);
        }
    });

    it.each<{ case: string; target: number | null; availableFlows?: { id: number }[]; blocked: boolean }>([
        { case: 'a target id, no flows list', target: 42, blocked: false },
        { case: 'no target id, no flows list', target: null, blocked: true },
        { case: 'no target id, a flows list', target: null, availableFlows: [{ id: 42 }], blocked: true },
        { case: 'a target id in the flows list', target: 42, availableFlows: [{ id: 42 }], blocked: false },
        { case: 'a target id not in the flows list', target: 99, availableFlows: [{ id: 42 }], blocked: true },
        { case: 'a target id and an empty flows list', target: 42, availableFlows: [], blocked: true },
    ])('blocks a subgraph node with $case: $blocked', ({ target, availableFlows, blocked }) => {
        const subgraphGraph = graph({ subgraph_node_list: [subgraphNode(10, target)] });

        const flow = buildFlowModelFromGraphDto(subgraphGraph, availableFlows);

        expect(flow.nodes.find((node) => node.type === NodeType.SUBGRAPH)?.isBlocked).toBe(blocked);
    });
});
