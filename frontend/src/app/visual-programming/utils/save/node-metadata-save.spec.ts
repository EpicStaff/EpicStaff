import { NodeType } from '@shared/models';

import { FlowModel } from '../../core/models/flow.model';
import { GraphNoteModel, NodeModel } from '../../core/models/node.model';
import { getNodeDiff } from './diff';
import { buildBulkSavePayload } from './payload';

const POSITION = { x: 10, y: 20 };

function baseNode(overrides: Record<string, unknown>): NodeModel {
    return {
        id: 'node-1',
        backendId: null,
        position: POSITION,
        ports: null,
        node_name: 'Node',
        color: '#123456',
        icon: 'ui/some-icon',
        size: { width: 311, height: 122 },
        input_map: {},
        output_variable_path: null,
        ...overrides,
    } as unknown as NodeModel;
}

function noteNode(size: { width: number; height: number }, backendId: number | null = 5): GraphNoteModel {
    return baseNode({
        type: NodeType.NOTE,
        backendId,
        size,
        data: { content: 'hello', backgroundColor: '#ffd1d1' },
    }) as GraphNoteModel;
}

function cdtNode(): NodeModel {
    return baseNode({
        type: NodeType.CLASSIFICATION_TABLE,
        data: {
            table: { condition_groups: [], node_name: 'Triage' },
            pre_computation: {},
            post_computation: {},
            prompts: {},
            default_llm_config: null,
        },
        explanations: {},
    });
}

function flow(nodes: NodeModel[]): FlowModel {
    return { nodes, connections: [], storageFilePermissions: [] };
}

function bulkPayloadFor(current: FlowModel, previous: FlowModel = flow([])): Record<string, unknown> {
    return buildBulkSavePayload(
        1,
        getNodeDiff(previous, current),
        { toCreate: [], toDelete: [], toUpdate: [] },
        current,
        new Map(),
        1,
        previous
    );
}

describe('node metadata save', () => {
    it('saves a resized note with its size and colour, and a classification table with its explanations', () => {
        const before = noteNode({ width: 420, height: 260 });
        const after = noteNode({ width: 500, height: 260 });

        const payload = bulkPayloadFor(flow([after, cdtNode()]), flow([before]));

        const [note] = payload['graph_note_list'] as { metadata: Record<string, unknown> }[];
        expect(note.metadata).toEqual({
            position: POSITION,
            size: { width: 500, height: 260 },
            backgroundColor: '#ffd1d1',
            fontSize: null,
            linkedRegion: null,
        });
        const [table] = payload['classification_decision_table_node_list'] as { metadata: Record<string, unknown> }[];
        expect(table.metadata).toEqual({ position: POSITION, explanations: {} });
    });
});
