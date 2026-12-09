import { NodeListItem } from '@shared/components';

import { RecycleBinContentGroup, RecycleBinItem } from '../models/recycle-bin.model';
import { rowContents, unlistedContentsCount } from './recycle-bin-rows.util';

function binItem(overrides: Partial<RecycleBinItem>): RecycleBinItem {
    return {
        key: 'agent-1',
        id: 1,
        source: 'agent',
        name: 'Writer',
        displayName: 'Writer',
        kind: 'Agent',
        deletedAt: new Date('2026-10-01T10:00:00Z'),
        daysLeft: 5,
        details: [],
        contents: [],
        hiddenContentsCount: 0,
        contentsCounts: [],
        contentsTotal: 0,
        ownerInBin: false,
        ...overrides,
    };
}

describe('unlistedContentsCount', () => {
    it.each([
        ['names past the cap still count, hidden ones do not', 5010, 3, 7],
        ['more hidden than unlisted never goes below zero', 5002, 4, 0],
    ])('at the cap: %s', (_description, contentsTotal, hiddenContentsCount, expected) => {
        const capped = binItem({
            contents: Array.from({ length: 5000 }, (_, index) => ({ name: `f${index}`, nodeType: 'file' })),
            hiddenContentsCount,
            contentsTotal,
        });

        expect(unlistedContentsCount(capped)).toBe(expected);
    });
});

describe('rowContents', () => {
    const VERSIONS: readonly RecycleBinContentGroup[] = [{ kind: 'flow_version', label: 'Versions' }];

    function named(count: number, nodeType: string): NodeListItem[] {
        return Array.from({ length: count }, (_, index) => ({ name: `${nodeType}-${index}`, nodeType }));
    }

    it('keeps one untitled list on a tab without groups', () => {
        const item = binItem({
            contents: named(3, 'task'),
            hiddenContentsCount: 2,
            contentsCounts: [{ kind: 'task', count: 10 }],
            contentsTotal: 10,
        });

        expect(rowContents(item, [], 'Nodes')).toEqual({
            count: 10,
            groupCounts: [],
            sections: [{ heading: null, contents: named(3, 'task'), moreCount: 5, listed: true }],
        });
    });

    it('heads the one list of a flow with no versions by its nodes count, with no versions list', () => {
        // 10 nodes: 3 named, 2 hidden, so 5 more.
        const flow = binItem({
            contents: named(3, 'task'),
            hiddenContentsCount: 2,
            contentsCounts: [{ kind: 'task', count: 10 }],
            contentsTotal: 10,
        });

        expect(rowContents(flow, VERSIONS, 'Nodes')).toEqual({
            count: 10,
            groupCounts: [0],
            sections: [
                { heading: { label: 'Nodes', count: 10 }, contents: named(3, 'task'), moreCount: 5, listed: true },
            ],
        });
    });

    it('gives no list to a flow with no contents at all', () => {
        expect(rowContents(binItem({}), VERSIONS, 'Nodes').sections).toEqual([]);
    });

    it('does not list an untitled list with nothing named, as on a key-value table', () => {
        const table = binItem({ contentsCounts: [{ kind: 'key', count: 7 }], contentsTotal: 7 });

        const result = rowContents(table, [], 'Keys');

        expect(result.count).toBe(7);
        expect(result.sections).toHaveLength(1);
        expect(result.sections[0].listed).toBe(false);
    });

    it('splits a flow into nodes then versions, each with its own count and "more"', () => {
        // 7 nodes (2 of them hidden, 3 named) and 5 versions (2 named).
        const flow = binItem({
            contents: [...named(3, 'task'), ...named(2, 'flow_version')],
            hiddenContentsCount: 2,
            contentsCounts: [
                { kind: 'task', count: 7 },
                { kind: 'flow_version', count: 5 },
            ],
            contentsTotal: 12,
        });

        const result = rowContents(flow, VERSIONS, 'Nodes');

        expect(result.count).toBe(7);
        expect(result.groupCounts).toEqual([5]);
        expect(result.sections).toEqual([
            { heading: { label: 'Nodes', count: 7 }, contents: named(3, 'task'), moreCount: 2, listed: true },
            {
                heading: { label: 'Versions', count: 5 },
                contents: named(2, 'flow_version'),
                moreCount: 3,
                listed: true,
            },
        ]);
        const moreTotal = result.sections.reduce((sum, section) => sum + section.moreCount, 0);
        expect(moreTotal).toBe(unlistedContentsCount(flow));
    });

    it('takes hidden contents off the nodes only, so unnamed versions can still be shown', () => {
        // Both nodes hidden, none of the 3 versions sent yet.
        const flow = binItem({
            hiddenContentsCount: 2,
            contentsCounts: [
                { kind: 'task', count: 2 },
                { kind: 'flow_version', count: 3 },
            ],
            contentsTotal: 5,
        });

        expect(rowContents(flow, VERSIONS, 'Nodes').sections).toEqual([
            { heading: { label: 'Nodes', count: 2 }, contents: [], moreCount: 0, listed: false },
            { heading: { label: 'Versions', count: 3 }, contents: [], moreCount: 3, listed: true },
        ]);
    });

    it('shows no empty nodes list when a flow holds only versions', () => {
        const flow = binItem({
            contents: named(3, 'flow_version'),
            contentsCounts: [{ kind: 'flow_version', count: 3 }],
            contentsTotal: 3,
        });

        const result = rowContents(flow, VERSIONS, 'Nodes');

        expect(result.count).toBe(0);
        expect(result.sections.map((section) => section.heading)).toEqual([{ label: 'Versions', count: 3 }]);
    });
});
