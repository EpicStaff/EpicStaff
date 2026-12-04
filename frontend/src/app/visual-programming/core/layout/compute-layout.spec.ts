import { IPoint } from '@foblex/2d';
import { NodeType } from '@shared/models';

import { NodeModel } from '../models/node.model';
import { routeAll } from '../routing/route-all';
import { computeLayout } from './compute-layout';
import { measure, wiresFromRoutes } from './quality/metrics';
import { connect, makeNode, withPorts, withPositions } from './testing/fixtures';

const agent = (id: string): NodeModel => makeNode(id, NodeType.AGENT);
const start = (): NodeModel => makeNode('start', NodeType.START);

describe('computeLayout', () => {
    it('terminates on a cycle and lays it out left to right', () => {
        const connections = [
            connect('c1', 'start', 'out', 'x'),
            connect('c2', 'x', 'out', 'y'),
            connect('c3', 'y', 'back', 'x'),
            connect('c4', 'y', 'out', 'z'),
        ];
        const positions = computeLayout(
            withPorts([start(), agent('x'), agent('y'), agent('z')], connections),
            connections
        );
        const x = (id: string): number => positions.get(id)!.x;

        expect(x('start')).toBeLessThan(x('x'));
        expect(x('x')).toBeLessThan(x('y'));
        expect(x('y')).toBeLessThan(x('z'));
    });

    it('never moves a pinned node and lands no arranged node on it', () => {
        // start → a → b, and a webhook trigger the user may not move wired into a. Every box is 330 × 100.
        const connections = [
            connect('c1', 'start', 'out', 'a'),
            connect('c2', 'a', 'out', 'b'),
            connect('c3', 'trigger', 'out', 'a'),
        ];
        const pinnedPosition: IPoint = { x: 0, y: 100 };
        const nodes = withPorts(
            [
                start(),
                agent('a'),
                agent('b'),
                makeNode('trigger', NodeType.WEBHOOK_TRIGGER, { position: pinnedPosition }),
            ],
            connections
        );

        const positions = computeLayout(nodes, connections, new Set(['trigger']));
        const placed = withPositions(nodes, positions);
        const report = measure(placed, wiresFromRoutes(placed, connections, routeAll(placed, connections), true));

        expect(positions).toEqual(
            new Map([
                ['start', { x: 460, y: 100 }],
                ['a', { x: 900, y: 100 }],
                ['b', { x: 1340, y: 100 }],
            ])
        );
        expect(report.nodeOverlaps).toBe(0);
        expect(computeLayout(nodes, connections, new Set(nodes.map((node) => node.id))).size).toBe(0);
    });
});
