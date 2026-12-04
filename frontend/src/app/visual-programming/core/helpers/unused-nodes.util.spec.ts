import { NodeType } from '@shared/models';

import { ConnectionModel } from '../models/connection.model';
import { NodeModel } from '../models/node.model';
import { findUnusedNodeIds } from './unused-nodes.util';

function makeNode(id: string, type: NodeType = NodeType.PYTHON): NodeModel {
    return { id, type } as unknown as NodeModel;
}

function makeConnection(sourceNodeId: string, targetNodeId: string): ConnectionModel {
    return { id: `${sourceNodeId}->${targetNodeId}`, sourceNodeId, targetNodeId } as unknown as ConnectionModel;
}

describe('findUnusedNodeIds', () => {
    it('reports every node no entry point reaches, and no note or reachable node', () => {
        const nodes = [
            makeNode('start', NodeType.START),
            makeNode('trigger', NodeType.WEBHOOK_TRIGGER),
            makeNode('used'),
            makeNode('loop'),
            makeNode('from-trigger'),
            makeNode('orphan'),
            makeNode('island-a'),
            makeNode('island-b'),
            makeNode('feeder'),
            makeNode('note', NodeType.NOTE),
        ];
        const connections = [
            makeConnection('start', 'used'),
            makeConnection('used', 'loop'),
            makeConnection('loop', 'used'),
            makeConnection('trigger', 'from-trigger'),
            makeConnection('island-a', 'island-b'),
            makeConnection('feeder', 'used'),
        ];

        expect(findUnusedNodeIds(nodes, connections)).toEqual(new Set(['orphan', 'island-a', 'island-b', 'feeder']));
    });
});
