import { IPoint } from '@foblex/2d';

import { getPortPosition } from '../geometry/port-position';
import { flow8, FlowFixture, stackedPair } from '../layout/testing/fixtures';
import { normalizeOrthogonalWaypoints, refreshFrozenWireWaypoints } from './orthogonal-route-shapes';
import { resolveWireEnds, routeAll } from './route-all';

describe('normalizeOrthogonalWaypoints', () => {
    // A forward wire as the router draws it: out 20+, a riser at x = 100, in.
    const source = { x: 0, y: 0 };
    const target = { x: 200, y: 100 };
    const routed = [
        { x: 100, y: 0 },
        { x: 100, y: 100 },
    ];

    it.each([
        [
            'moves the riser to where its dragged middle point went',
            [routed[0], { x: 140, y: 50 }, routed[1]],
            [
                { x: 140, y: 0 },
                { x: 140, y: 100 },
            ],
        ],
        [
            'keeps the source stub and jogs to the new row when the first stub is dragged',
            [{ x: 50, y: -40 }, ...routed],
            [
                { x: 20, y: 0 },
                { x: 20, y: -40 },
                { x: 100, y: -40 },
                { x: 100, y: 100 },
            ],
        ],
        [
            'keeps the target stub when the last stub is dragged',
            [...routed, { x: 150, y: 140 }],
            [
                { x: 100, y: 0 },
                { x: 100, y: 140 },
                { x: 180, y: 140 },
                { x: 180, y: 100 },
            ],
        ],
        [
            // No waypoints: the builder drew the fallback, whose one candidate sits on the riser.
            'turns the fallback wire’s dragged candidate into a riser at its x',
            [{ x: 140, y: 50 }],
            [
                { x: 140, y: 0 },
                { x: 140, y: 100 },
            ],
        ],
        [
            // The 2 px vertical segment is shorter than the minimum bridge, so it folds away.
            'collapses a jog shorter than the minimum bridge into a straight riser',
            [
                { x: 100, y: 0 },
                { x: 100, y: 2 },
                { x: 150, y: 2 },
                { x: 150, y: 100 },
            ],
            [
                { x: 150, y: 0 },
                { x: 150, y: 100 },
            ],
        ],
        [
            'removes backtracks along one line',
            [
                { x: 100, y: 0 },
                { x: 100, y: 160 },
                { x: 100, y: 100 },
                { x: 60, y: 100 },
            ],
            routed,
        ],
        [
            'pushes a bend right of the target port back to the target stub',
            [
                { x: 100, y: 0 },
                { x: 100, y: 60 },
                { x: 230, y: 60 },
                { x: 230, y: 100 },
            ],
            [
                { x: 100, y: 0 },
                { x: 100, y: 60 },
                { x: 180, y: 60 },
                { x: 180, y: 100 },
            ],
        ],
        [
            'drops a candidate released on its own segment (a no-op insert)',
            [routed[0], { x: 101, y: 30 }, routed[1]],
            routed,
        ],
        [
            'pushes a bend closer than a stub to its port out to 20 px',
            [
                { x: 8, y: 0 },
                { x: 8, y: 100 },
            ],
            [
                { x: 20, y: 0 },
                { x: 20, y: 100 },
            ],
        ],
    ])('%s', (_label, dragged, expected) => {
        expect(normalizeOrthogonalWaypoints(source, dragged, target)).toEqual(expected);
    });

    it.each([
        [
            'bumps a straight wire out between its two stubs',
            { x: 0, y: 0 },
            [{ x: 100, y: -50 }],
            { x: 200, y: 0 },
            [
                { x: 20, y: 0 },
                { x: 20, y: -50 },
                { x: 180, y: -50 },
                { x: 180, y: 0 },
            ],
        ],
        [
            // Back along the source row: without (230, 0) the wire would leave the source leftwards.
            'keeps a reversal next to a port when dropping it would turn the port leg around',
            { x: 200, y: 0 },
            [
                { x: 230, y: 0 },
                { x: -20, y: 0 },
                { x: -20, y: 100 },
            ],
            { x: 0, y: 100 },
            [
                { x: 230, y: 0 },
                { x: -20, y: 0 },
                { x: -20, y: 100 },
            ],
        ],
        [
            // Flow 8 on the canvas: the riser's candidate dragged past the target port's x.
            'stops a riser dragged past the target at the target stub end',
            { x: 1915, y: 470 },
            [
                { x: 2117.7, y: 470 },
                { x: 2192.8, y: 610 },
                { x: 2117.7, y: 750 },
            ],
            { x: 2175, y: 750 },
            [
                { x: 2155, y: 470 },
                { x: 2155, y: 750 },
            ],
        ],
    ])('%s', (_label, wireSource, dragged, wireTarget, expected) => {
        expect(normalizeOrthogonalWaypoints(wireSource, dragged, wireTarget)).toEqual(expected);
    });

    function normalizedRoutes({ nodes, connections }: FlowFixture): Map<string, [IPoint[], IPoint[]]> {
        const nodesById = new Map(nodes.map((node) => [node.id, node]));
        const result = new Map<string, [IPoint[], IPoint[]]>();
        for (const [id, points] of routeAll(nodes, connections)) {
            const ends = resolveWireEnds(connections.find((connection) => connection.id === id)!, nodesById)!;
            const wireSource = getPortPosition(ends.sourceNode, ends.sourcePort);
            const wireTarget = getPortPosition(ends.targetNode, ends.targetPort);
            result.set(id, [points, normalizeOrthogonalWaypoints(wireSource, points, wireTarget)]);
        }
        return result;
    }

    it('leaves the router’s output unchanged (stacked pair, flow 8)', () => {
        for (const fixture of [stackedPair(), flow8()]) {
            const routes = normalizedRoutes(fixture);
            expect(routes.size).toBe(fixture.connections.length);
            for (const [id, [points, normalized]] of routes) {
                expect({ id, points: normalized }).toEqual({ id, points });
            }
        }
    });
});

describe('refreshFrozenWireWaypoints', () => {
    it('keeps an orthogonal hand-drawn wire as is, and collapses a short bridge without recreating it when the target moves back', () => {
        const source = { x: 0, y: 100 };
        const orthogonal = [
            { x: 200, y: 100 },
            { x: 200, y: 400 },
            { x: 500, y: 400 },
            { x: 500, y: 200 },
        ];
        expect(refreshFrozenWireWaypoints(source, orthogonal, { x: 600, y: 200 })).toEqual(orthogonal);

        // U-shaped wire whose last waypoint sits 2 px above the target row.
        const waypoints = [
            { x: 200, y: 100 },
            { x: 200, y: 400 },
            { x: 500, y: 400 },
            { x: 500, y: 398 },
        ];

        // The target moves to y 396: the last waypoint snaps onto it, leaving a 4-px bridge to collapse.
        const afterCollapse = refreshFrozenWireWaypoints(source, waypoints, { x: 600, y: 396 });

        expect(afterCollapse).toEqual([
            { x: 200, y: 100 },
            { x: 200, y: 396 },
        ]);
        // The target moves back up: the wire stays one riser, the U is not recreated.
        expect(refreshFrozenWireWaypoints(source, afterCollapse, { x: 600, y: 200 })).toEqual([
            { x: 200, y: 100 },
            { x: 200, y: 200 },
        ]);
    });

    it('snaps a first waypoint within 3 px of the source row', () => {
        const waypoints = [
            { x: 80, y: 102 },
            { x: 80, y: 200 },
        ];

        expect(refreshFrozenWireWaypoints({ x: 0, y: 100 }, waypoints, { x: 200, y: 200 })).toEqual([
            { x: 80, y: 100 },
            { x: 80, y: 200 },
        ]);
    });
});
