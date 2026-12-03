import { SubGraphNode } from '../../../core/models/subgraph-node.model';
import { mapSubGraphNodeToModel } from './subgraph-node.mapper';

const DTO: SubGraphNode = {
    id: 21,
    uuid: '00000000-0000-4000-8000-000000000021',
    created_at: '2026-01-01T00:00:00Z',
    node_number: 2,
    node_name: 'Billing',
    graph: 1,
    subgraph: 7,
    subgraph_detail: { id: 7, uuid: 'invoices-uuid', name: 'Invoices', description: '', tags: [] },
    input_map: {},
    output_variable_path: null,
    metadata: {},
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

describe('mapSubGraphNodeToModel', () => {
    it.each([
        { dto: undefined, expected: false }, // an old export or version without the field
        { dto: true, expected: true },
        { dto: false, expected: false },
    ])('maps separate_session $dto from the DTO to $expected', ({ dto, expected }) => {
        expect(mapSubGraphNodeToModel({ ...DTO, separate_session: dto }).separate_session).toBe(expected);
    });
});
