import { NodeType } from '@shared/models';

import { ConnectionModel } from '../models/connection.model';
import { NodeModel } from '../models/node.model';
import { CustomPortId, ViewPort } from '../models/port.model';
import { buildInsertionConnections, findConnectionUnderNode } from './drop-on-connection.util';

function makePort(
    nodeId: string,
    role: string,
    portType: ViewPort['port_type'],
    position: ViewPort['position']
): ViewPort {
    return {
        id: `${nodeId}_${role}` as CustomPortId,
        port_type: portType,
        role,
        multiple: false,
        label: role,
        allowedConnections: [],
        position,
    };
}

function makeNode(
    id: string,
    type: NodeType,
    position: { x: number; y: number },
    ports: ViewPort[],
    size = { width: 200, height: 100 }
): NodeModel {
    return {
        id,
        backendId: null,
        type,
        position,
        size,
        ports,
        node_name: id,
        input_map: {},
        output_variable_path: null,
        data: null,
    } as unknown as NodeModel;
}

function makeConnection(
    sourceNodeId: string,
    targetNodeId: string,
    sourcePortId: string,
    targetPortId: string
): ConnectionModel {
    return {
        id: `${sourcePortId}+${targetPortId}`,
        category: 'default',
        sourceNodeId,
        targetNodeId,
        sourcePortId: sourcePortId as CustomPortId,
        targetPortId: targetPortId as CustomPortId,
        behavior: 'fixed',
        type: 'segment',
        data: null,
    };
}

describe('findConnectionUnderNode', () => {
    it.each([
        [{ x: 200, y: 0 }, true],
        [{ x: 200, y: 300 }, false],
    ])('finds the connection under a node dropped at %j: %s', (dropPosition, expectedFound) => {
        const nodeA = makeNode('a', NodeType.AGENT, { x: 0, y: 0 }, [makePort('a', 'out', 'output', 'right')]);
        const nodeB = makeNode('b', NodeType.TASK, { x: 400, y: 0 }, [makePort('b', 'in', 'input', 'left')]);
        const connection = makeConnection('a', 'b', 'a_out', 'b_in');
        const dropped = makeNode('d', NodeType.AGENT, dropPosition, [
            makePort('d', 'in', 'input', 'left'),
            makePort('d', 'out', 'output', 'right'),
        ]);

        const nodesById = new Map([nodeA, nodeB, dropped].map((n) => [n.id, n]));
        expect(findConnectionUnderNode(dropped, [connection], nodesById)).toBe(expectedFound ? connection : null);
    });

    it('skips connections that touch the dragged node', () => {
        const nodeA = makeNode('a', NodeType.AGENT, { x: 0, y: 0 }, [makePort('a', 'out', 'output', 'right')]);
        const dropped = makeNode('d', NodeType.TASK, { x: 100, y: 0 }, [
            makePort('d', 'in', 'input', 'left'),
            makePort('d', 'out', 'output', 'right'),
        ]);
        const connection = makeConnection('a', 'd', 'a_out', 'd_in');

        const nodesById = new Map([nodeA, dropped].map((n) => [n.id, n]));
        const result = findConnectionUnderNode(dropped, [connection], nodesById);
        expect(result).toBeNull();
    });
});

describe('buildInsertionConnections', () => {
    const connection = makeConnection('a', 'b', 'a_out', 'b_in');

    it('rewires source -> dropped node -> target in place of the connection it was dropped on', () => {
        const node = makeNode('d', NodeType.AGENT, { x: 100, y: 100 }, [
            makePort('d', 'agent-in', 'input', 'left'),
            makePort('d', 'agent-out', 'output', 'right'),
        ]);

        const result = buildInsertionConnections(node, connection);

        expect(result?.connectionToRemove).toBe(connection);
        expect(result?.newConnections).toEqual([
            expect.objectContaining({
                sourceNodeId: 'a',
                sourcePortId: 'a_out',
                targetNodeId: 'd',
                targetPortId: 'd_agent-in',
            }),
            expect.objectContaining({
                sourceNodeId: 'd',
                sourcePortId: 'd_agent-out',
                targetNodeId: 'b',
                targetPortId: 'b_in',
            }),
        ]);
    });

    it.each([NodeType.TABLE, NodeType.CLASSIFICATION_TABLE])(
        'leaves a %s node through its default port, not a per-row one',
        (type) => {
            const node = makeNode('d', type, { x: 100, y: 100 }, [
                makePort('d', 'table-in', 'input', 'left'),
                makePort('d', 'decision-out-row1', 'output', 'right'),
                makePort('d', 'decision-default', 'output', 'right'),
            ]);

            expect(buildInsertionConnections(node, connection)?.newConnections[1].sourcePortId).toBe(
                'd_decision-default'
            );
        }
    );

    it.each<[string, ViewPort[] | null]>([
        ['no input port', [makePort('d', 'out', 'output', 'right')]],
        ['no output port', [makePort('d', 'in', 'input', 'left')]],
        ['no ports at all', null],
    ])('does not insert a node with %s', (_case, ports) => {
        const node = makeNode('d', NodeType.AGENT, { x: 100, y: 100 }, []);
        node.ports = ports;

        expect(buildInsertionConnections(node, connection)).toBeNull();
    });
});
