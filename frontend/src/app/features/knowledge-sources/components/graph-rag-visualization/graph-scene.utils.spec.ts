// Pins the layout rules of the graph: which nodes the cluster force pulls and how far, which links it weakens,
// and when a 3D layout starts over from random positions. Domain layer: pure functions, no test doubles.
import { ForceLayoutNode } from './graph-scene.model';
import { createCommunityClusterForce, getCommunityLinkStrengths, getLayoutStartPositions } from './graph-scene.utils';

describe('createCommunityClusterForce', () => {
    it('pulls each community toward its own centroid and leaves unclustered and single nodes alone', () => {
        const nodes: ForceLayoutNode[] = [
            { x: 0, y: 0, vx: 0, vy: 0 },
            { x: 2, y: 4, vx: 0, vy: 0 },
            { x: 100, y: 0, vx: 0, vy: 0 },
            { x: 104, y: 0, vx: 0, vy: 0 },
            { x: 50, y: 50, vx: 0, vy: 0 },
            { x: -50, y: 30, vx: 0, vy: 0 },
        ];
        const force = createCommunityClusterForce(nodes, ['a', 'a', 'b', 'b', null, 'c'], 0.5, 2);

        force(0.5);

        // Pull = strength 0.5 × alpha 0.5 = 0.25 of the distance to the community centroid.
        expect(nodes.map((node) => [node.vx, node.vy])).toEqual([
            [0.25, 0.5],
            [-0.25, -0.5],
            [0.5, 0],
            [-0.5, 0],
            [0, 0],
            [0, 0],
        ]);
    });
});

describe('getCommunityLinkStrengths', () => {
    it('weakens only links between two different communities', () => {
        // Node degrees: 0 → 1, 1 → 2, 2 → 2, 3 → 1, so d3's default strength is 1 / min(degrees).
        const links = [
            { sourceIndex: 0, targetIndex: 1 },
            { sourceIndex: 1, targetIndex: 2 },
            { sourceIndex: 2, targetIndex: 3 },
        ];

        expect(getCommunityLinkStrengths(links, ['a', 'a', 'b', null], 0.1)).toEqual([
            expect.closeTo(1),
            expect.closeTo(0.05),
            expect.closeTo(1),
        ]);
    });
});

describe('getLayoutStartPositions', () => {
    // A fixed random draw of 0.75 lands at (0.75 − 0.5) × INITIAL_LAYOUT_SPREAD = 50 on every axis.
    const reseeded = { x: 50, y: 50, z: 50 };
    const random = (): number => 0.75;

    it('starts flat data over in 3D, keeps a laid-out 3D layout, and drops depth in 2D', () => {
        const flat = [
            { x: 30, y: -40, z: 0 },
            { x: -12, y: 8, z: 0 },
        ];
        const laidOut3D = [
            { x: 30, y: -40, z: 0 },
            { x: -12, y: 8, z: 7 },
        ];

        expect(getLayoutStartPositions(flat, true, random)).toEqual([reseeded, reseeded]);
        expect(getLayoutStartPositions(laidOut3D, true, random)).toEqual([
            { x: 30, y: -40, z: 0 },
            { x: -12, y: 8, z: 7 },
        ]);
        expect(getLayoutStartPositions(laidOut3D, false, random)).toEqual([
            { x: 30, y: -40, z: undefined },
            { x: -12, y: 8, z: undefined },
        ]);
    });
});
