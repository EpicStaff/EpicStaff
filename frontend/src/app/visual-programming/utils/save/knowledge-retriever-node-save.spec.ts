import { FlowModel } from '../../core/models/flow.model';
import { GetKnowledgeRetrieverNodeRequest } from '../../core/models/knowledge-retriever-node.model';
import { KnowledgeRetrieverNodeModel } from '../../core/models/node.model';
import { mapKnowledgeRetrieverNodeToModel } from '../load/nodes/knowledge-retriever-node.mapper';
import { getNodeDiff } from './diff';
import { buildBulkSavePayload } from './payload';

const dto: GetKnowledgeRetrieverNodeRequest = {
    id: 0,
    uuid: '00000000-0000-4000-8000-0000000000a1',
    graph: 1,
    source_collection: 5,
    search_configs: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    metadata: {},
    node_name: 'Knowledge Retriever #1',
    node_number: null,
    input_map: {},
    output_variable_path: 'variables.context',
    query: 'what is {variables.topic}',
    search_method: null,
    rag_type: 'naive',
    rag_id: 7,
    continue_on_search_error: false,
    content_hash: null,
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

const emptyConnectionDiff = { toCreate: [], toDelete: [], toUpdate: [] };

describe('knowledge-retriever node save', () => {
    it('saves a node whose only change is turning on "Continue if search fails"', () => {
        const saved = mapKnowledgeRetrieverNodeToModel({ ...dto, id: 40 });
        const toggled: KnowledgeRetrieverNodeModel = {
            ...saved,
            data: { ...saved.data, continue_on_search_error: true },
        };
        const previous: FlowModel = { nodes: [saved], connections: [], storageFilePermissions: [] };
        const current: FlowModel = { nodes: [toggled], connections: [], storageFilePermissions: [] };

        const diff = getNodeDiff(previous, current);
        const payload = buildBulkSavePayload(1, diff, emptyConnectionDiff, current, new Map(), 1, previous);

        expect(payload['knowledge_node_list']).toEqual([
            expect.objectContaining({ id: 40, continue_on_search_error: true }),
        ]);
    });
});
