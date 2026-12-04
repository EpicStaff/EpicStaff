import { computeLayout } from '../layout/compute-layout';
import { measure, QualityReport, wiresFromRoutes } from '../layout/quality/metrics';
import {
    flow6PortAlignedTable,
    flow6RelocatesPinned,
    flow6RowPinnedChildren,
    flow8,
    FlowFixture,
    isolatedNodes,
    selfLoop,
    stackedPair,
    threeCycle,
    twoComponents,
    withPositions,
} from '../layout/testing/fixtures';
import { randomGraph, scatteredPositions } from '../layout/testing/random-graphs';
import { routeAll } from './route-all';

/**
 * Router hard rules (defined in ../layout/quality/metrics.ts) on the golden fixtures (raw and
 * arranged) and on the seeded corpus (seeds 1..200 arranged, 201..300 scattered): no wire through
 * a node, no collinear overlap, no self-intersection, stubs of at least 20 px, stacked pairs
 * returning through their gap, no kinks — and every drawable wire routed.
 */

const HARD_RULES = [
    'wireThroughNode',
    'collinearOverlaps',
    'selfIntersections',
    'badStubs',
    'stackedGapViolations',
    'shortSegments',
] as const;

// Only the fixtures whose raw positions are a real canvas; the flow-6 shapes all sit at (0, 0).
const PLACED_FIXTURES: (() => FlowFixture)[] = [
    flow8,
    () => stackedPair(),
    selfLoop,
    threeCycle,
    twoComponents,
    isolatedNodes,
];
const ALL_FIXTURES: (() => FlowFixture)[] = [
    ...PLACED_FIXTURES,
    flow6PortAlignedTable,
    flow6RowPinnedChildren,
    flow6RelocatesPinned,
];

function arranged({ nodes, connections }: FlowFixture): FlowFixture {
    return { nodes: withPositions(nodes, computeLayout(nodes, connections)), connections };
}

function scattered({ nodes, connections }: FlowFixture, seed: number): FlowFixture {
    return { nodes: withPositions(nodes, scatteredPositions(nodes, seed)), connections };
}

function seeds(from: number, to: number): number[] {
    return Array.from({ length: to - from + 1 }, (_, index) => from + index);
}

function summary(fixtures: FlowFixture[]): Record<string, number> {
    const total: Record<string, number> = Object.fromEntries([...HARD_RULES, 'wires'].map((key) => [key, 0]));
    for (const { nodes, connections } of fixtures) {
        const report: QualityReport = measure(
            nodes,
            wiresFromRoutes(nodes, connections, routeAll(nodes, connections), true)
        );
        for (const key of [...HARD_RULES, 'wires'] as const) total[key] += report[key];
    }
    return total;
}

describe('routeAll quality gates', () => {
    it('breaks no hard rule and routes every drawable wire across fixtures and random graphs', () => {
        const parts = {
            'fixtures, raw positions': summary(PLACED_FIXTURES.map((build) => build())),
            'fixtures, arranged': summary(ALL_FIXTURES.map((build) => arranged(build()))),
            'seeds 1..200, arranged': summary(
                seeds(1, 200).map((seed) => arranged(randomGraph(seed, { withTables: seed <= 100 })))
            ),
            'seeds 201..300, scattered': summary(
                seeds(201, 300).map((seed) => scattered(randomGraph(seed, { withTables: seed % 2 === 0 }), seed))
            ),
        };
        const clean = Object.fromEntries(HARD_RULES.map((rule) => [rule, 0]));

        expect(parts).toEqual({
            'fixtures, raw positions': { ...clean, wires: 24 },
            'fixtures, arranged': { ...clean, wires: 48 },
            'seeds 1..200, arranged': { ...clean, wires: 2165 },
            'seeds 201..300, scattered': { ...clean, wires: 1066 },
        });
    });
});
