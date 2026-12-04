import { NodeType } from '@shared/models';

import { liveGraph, livePython, liveSubgraph, liveTask } from '../utils/testing/live-graph.fixture';
import { NodeAuthorshipStore } from './node-authorship.store';

const UNKNOWN = { created_by: null, created_at: null, last_edited_by: null, last_edited_at: null };

const authorshipOfRow = (row: typeof livePython | typeof liveTask | typeof liveSubgraph) => ({
    created_by: row.created_by,
    created_at: row.created_at,
    last_edited_by: row.last_edited_by,
    last_edited_at: row.last_edited_at,
});

describe('NodeAuthorshipStore', () => {
    it('reads only the four authorship fields of every switched-on node list, keyed by type and id', () => {
        const store = new NodeAuthorshipStore();

        store.replaceFromGraph(liveGraph);

        expect(store.authorshipOf({ type: NodeType.PYTHON, backendId: livePython.id })).toEqual(
            authorshipOfRow(livePython)
        );
        expect(store.authorshipOf({ type: NodeType.TASK, backendId: liveTask.id })).toEqual(authorshipOfRow(liveTask));
        // The same id under another type is another row.
        expect(store.authorshipOf({ type: NodeType.TASK, backendId: livePython.id })).toEqual(UNKNOWN);
        expect(store.authorshipOf({ type: NodeType.SUBGRAPH, backendId: liveSubgraph.id })).toEqual(
            authorshipOfRow(liveSubgraph)
        );
    });
});
