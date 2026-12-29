import { NodeType } from '@shared/models';

import { GraphDto } from '../../../features/flows/models/graph.model';
import { FlowModel } from '../../core/models/flow.model';
import { getNodeDiff } from '../save/diff';
import { LIVE_NODE_ID as ID, liveGraph, livePython, liveTask } from '../testing/live-graph.fixture';
import { mapGraphDtoToFlowModel } from './map-graph-dto-to-flow-model';

/** The number after the highest one any node of `graph` holds: what the loader gives a node it must renumber. */
function nextFreeNumber(graph: GraphDto): number {
    const numbers = Object.entries(graph)
        .filter(([key, value]) => key.endsWith('_list') && Array.isArray(value))
        .flatMap(([, items]) => (items as { node_number?: number | null }[]).map((item) => item.node_number ?? 0));
    return Math.max(...numbers) + 1;
}

describe('mapGraphDtoToFlowModel', () => {
    it('gives a duplicate node number the next free one and keeps the first holder', () => {
        const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
        const graph: GraphDto = {
            ...liveGraph,
            python_node_list: [{ ...livePython, node_number: 2 }],
            task_node_list: [{ ...liveTask, node_number: 2 }],
        };

        const numbers = new Map(mapGraphDtoToFlowModel(graph).nodes.map((node) => [node.backendId, node.nodeNumber]));

        expect(numbers.get(ID.python)).toBe(2);
        expect(numbers.get(ID.task)).toBe(nextFreeNumber(graph));
        warn.mockRestore();
    });

    it('leaves the save diff empty when only the stored size differs', () => {
        const staleSize = { width: 999, height: 999 };
        const withStaleSizes = Object.fromEntries(
            Object.entries(liveGraph).map(([key, value]) => [
                key,
                key.endsWith('_list') && key !== 'edge_list'
                    ? (value as { metadata: object }[]).map((node) => ({
                          ...node,
                          metadata: { ...node.metadata, size: staleSize },
                      }))
                    : value,
            ])
        ) as unknown as GraphDto;
        const loaded = mapGraphDtoToFlowModel(withStaleSizes);
        const savedWithOldSizes = { ...loaded, nodes: loaded.nodes.map((node) => ({ ...node, size: staleSize })) };

        const diff = getNodeDiff(savedWithOldSizes, loaded);

        for (const nodeDiff of Object.values(diff)) {
            expect(nodeDiff.toCreate).toEqual([]);
            expect(nodeDiff.toUpdate).toEqual([]);
            expect(nodeDiff.toDelete).toEqual([]);
        }
    });
});

/** Every node's badge number, keyed by its backend id. */
function numbersByBackendId(flow: FlowModel): Map<number | null, number | undefined> {
    return new Map(flow.nodes.map((node) => [node.backendId, node.nodeNumber]));
}

/** `liveGraph` with every node carrying a stale `metadata.nodeNumber`, as rows saved before numbers moved off metadata did. */
function withStaleMetadataNumbers(graph: GraphDto): GraphDto {
    const stale = Object.fromEntries(
        Object.entries(graph).map(([key, value]) => [
            key,
            key.endsWith('_list') && key !== 'edge_list'
                ? (value as { metadata: object }[]).map((node) => ({
                      ...node,
                      metadata: { ...node.metadata, nodeNumber: 99 },
                  }))
                : value,
        ])
    );
    return stale as unknown as GraphDto;
}

describe('mapGraphDtoToFlowModel node numbers', () => {
    let warn: ReturnType<typeof vi.spyOn>;

    beforeEach(() => {
        warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    });

    afterEach(() => {
        warn.mockRestore();
    });

    it.each([
        ['python_node_list', ID.python, 1],
        ['task_node_list', ID.task, 2],
        ['agent_node_list', ID.agent, 3],
        ['file_extractor_node_list', ID.fileExtractor, 4],
        ['audio_transcription_node_list', ID.audio, 5],
        ['subgraph_node_list', ID.subgraph, 6],
        ['webhook_trigger_node_list', ID.webhook, 7],
        ['telegram_trigger_node_list', ID.telegram, 8],
        ['schedule_trigger_node_list', ID.schedule, 9],
        ['decision_table_node_list', ID.decisionTable, 10],
        ['classification_decision_table_node_list', ID.classificationTable, 11],
        ['knowledge_node_list', ID.knowledge, 12],
        ['key_value_node_list', ID.keyValue, 13],
    ])('takes the %s badge from node_number, not from a stale metadata.nodeNumber', (_list, backendId, expected) => {
        const flow = mapGraphDtoToFlowModel(withStaleMetadataNumbers(liveGraph));

        expect(numbersByBackendId(flow).get(backendId)).toBe(expected);
    });

    it.each([
        ['Start', ID.start],
        ['End', ID.end],
        ['Note', ID.note],
    ])('leaves the %s node without a number', (_type, backendId) => {
        const flow = mapGraphDtoToFlowModel(withStaleMetadataNumbers(liveGraph));

        const numbers = numbersByBackendId(flow);
        expect(numbers.has(backendId)).toBe(true);
        expect(numbers.get(backendId)).toBeUndefined();
    });

    it('numbers a numbered node the backend sent without a number', () => {
        const graph: GraphDto = { ...liveGraph, python_node_list: [{ ...livePython, node_number: null }] };

        const flow = mapGraphDtoToFlowModel(graph);

        expect(numbersByBackendId(flow).get(ID.python)).toBe(nextFreeNumber(graph));
        expect(flow.nodes.find((node) => node.type === NodeType.START)?.nodeNumber).toBeUndefined();
    });
});
