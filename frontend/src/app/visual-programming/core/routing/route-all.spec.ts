import { IPoint } from '@foblex/2d';
import { NodeType } from '@shared/models';

import { measure, QualityReport, wiresFromRoutes } from '../layout/quality/metrics';
import { connect, FlowFixture, makeNode, port, withPorts } from '../layout/testing/fixtures';
import { ConnectionModel } from '../models/connection.model';
import { NodeModel } from '../models/node.model';
import { routeAll } from './route-all';

function python(id: string, x: number, y: number): NodeModel {
    return makeNode(id, NodeType.PYTHON, { height: 60, position: { x, y } });
}

function wired(nodes: NodeModel[], connections: ConnectionModel[]): FlowFixture {
    return { nodes: withPorts(nodes, connections), connections };
}

function report({ nodes, connections }: FlowFixture, routes: Map<string, IPoint[]>): QualityReport {
    return measure(nodes, wiresFromRoutes(nodes, connections, routes, true));
}

function verticalXs(points: IPoint[]): number[] {
    return points.slice(1).flatMap((point, index) => (point.x === points[index].x ? [point.x] : []));
}

describe('routeAll', () => {
    it('skips stale connections and connections on top/bottom ports without throwing', () => {
        const topPortNode = makeNode('c', NodeType.PYTHON, {
            height: 60,
            position: { x: 0, y: 300 },
            ports: [port('c', 'c-top', 'top')],
        });
        const nodes = [
            ...withPorts([python('a', 0, 0), python('b', 600, 0)], [connect('ok', 'a', 'out', 'b', 'in')]),
            topPortNode,
        ];
        const connections = [
            connect('ok', 'a', 'out', 'b', 'in'),
            connect('missing-node', 'a', 'out', 'ghost', 'in'),
            connect('missing-port', 'a', 'nowhere', 'b', 'in'),
            connect('top-port', 'a', 'out', 'c', 'c-top'),
        ];

        expect([...routeAll(nodes, connections).keys()]).toEqual(['ok']);
    });

    it('leaves a user-adjusted wire out of the result but keeps others off its corridor', () => {
        const free = wired([python('a', 0, 0), python('b', 800, 300)], [connect('w', 'a', 'out', 'b', 'in')]);
        const [riserX] = verticalXs(routeAll(free.nodes, free.connections).get('w')!);
        // c → d is hand-drawn with its riser on exactly the line the free route takes.
        const frozen: ConnectionModel = {
            ...connect('frozen', 'c', 'out', 'd', 'in'),
            userAdjustedWaypoints: true,
            waypoints: [
                { x: riserX, y: -270 },
                { x: riserX, y: 630 },
            ],
        };
        const fixture = wired(
            [python('a', 0, 0), python('b', 800, 300), python('c', -700, -300), python('d', 1400, 600)],
            [connect('w', 'a', 'out', 'b', 'in'), frozen]
        );

        const routes = routeAll(fixture.nodes, fixture.connections);

        expect([...routes.keys()]).toEqual(['w']);
        const withFrozen = new Map(routes).set('frozen', frozen.waypoints!);
        expect(verticalXs(routes.get('w')!)).not.toContain(riserX);
        expect(report(fixture, withFrozen).collinearOverlaps).toBe(0);
    });

    it('returns the same route for every wire on each run when nodes overlap, without throwing', () => {
        vi.spyOn(console, 'warn').mockImplementation(() => undefined);
        // `b` sits on top of `c`, so b's input stub ends inside c's padded box, and `a`'s stub inside `a2`.
        const fixture = wired(
            [python('a', 0, 0), python('a2', 340, 0), python('b', 900, 300), python('c', 890, 290)],
            [
                connect('ab', 'a', 'out', 'b', 'in'),
                connect('ac', 'a', 'out', 'c', 'in'),
                connect('a2b', 'a2', 'out', 'b', 'in'),
            ]
        );

        const first = routeAll(fixture.nodes, fixture.connections);
        const second = routeAll(fixture.nodes, fixture.connections);

        expect([...first.keys()].sort()).toEqual(['a2b', 'ab', 'ac']);
        expect(second).toEqual(first);
        vi.restoreAllMocks();
    });
});
