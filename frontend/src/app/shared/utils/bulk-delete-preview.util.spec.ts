import {
    BulkDeleteGroup,
    BulkDeleteResponse,
    BulkDeleteTarget,
    BulkDeleteUsageBucket,
    BulkDeleteUsageReport,
} from '@shared/models';
import { describe, expect, it } from 'vitest';

import { buildBulkDeletePreview } from './bulk-delete-preview.util';

const noopTarget: BulkDeleteTarget = {
    previewBulkDelete: () => {
        throw new Error('not used in this spec');
    },
    bulkDelete: () => {
        throw new Error('not used in this spec');
    },
    removeFromCache: () => {},
};

function group(items: { id: number; name: string }[], label = { singular: 'flow', plural: 'flows' }): BulkDeleteGroup {
    return { target: noopTarget, label, items };
}

function response(overrides: Partial<BulkDeleteResponse> = {}): BulkDeleteResponse {
    return {
        dry_run: true,
        deleted_count: 0,
        deleted_ids: [],
        deletable_ids: [],
        not_found_ids: [],
        skipped: [],
        usage: {},
        ...overrides,
    };
}

function bucket(overrides: Partial<BulkDeleteUsageBucket>): BulkDeleteUsageBucket {
    return {
        resource_type: 'flows',
        visible_count: 1,
        visible_sample: [],
        truncated: false,
        ...overrides,
    };
}

function usageReport(buckets: BulkDeleteUsageBucket[]): BulkDeleteUsageReport {
    return { blocked: false, by_resource_type: buckets };
}

/** The usage lines the preview gives the single deletable item 1 for the given report. */
function usageOf(report: BulkDeleteUsageReport | undefined) {
    const usage: Record<string, BulkDeleteUsageReport> = report ? { '1': report } : {};
    return buildBulkDeletePreview(group([{ id: 1, name: 'Alpha' }]), response({ deletable_ids: [1], usage }))
        .deletable[0].usage;
}

describe('buildBulkDeletePreview', () => {
    it('splits items into deletable, blocked and not-found, preserving group.items order', () => {
        const items = [
            { id: 1, name: 'Alpha' },
            { id: 2, name: 'Beta' },
            { id: 3, name: 'Gamma' },
            { id: 4, name: 'Delta' },
        ];
        const res = response({
            deletable_ids: [1, 3],
            skipped: [{ id: 2, reason: 'in_use_restricted' }],
            not_found_ids: [4],
        });

        const preview = buildBulkDeletePreview(group(items), res);

        expect(preview.deletable.map((item) => item.name)).toEqual(['Alpha', 'Gamma']);
        expect(preview.blocked).toEqual([{ id: 2, name: 'Beta', usage: [] }]);
        expect(preview.notFound).toEqual([{ id: 4, name: 'Delta' }]);
    });

    it('describes only the usage the caller can see, naming hidden rows by id', () => {
        expect(
            usageOf(
                usageReport([
                    bucket({
                        resource_type: 'agents',
                        visible_count: 2,
                        visible_sample: [{ resource_type: 'agents', id: 42, name: null }],
                    }),
                    bucket({ resource_type: 'flows', visible_count: 0 }),
                ])
            )
        ).toEqual([{ label: 'agents', count: 2, sampleNames: ['#42'], hasMore: true }]);
    });

    it('says more rows use the item when the server truncated the sample, even if every visible row is listed', () => {
        expect(
            usageOf(
                usageReport([
                    bucket({ visible_sample: [{ resource_type: 'flows', id: 5, name: 'F1' }], truncated: true }),
                ])
            )
        ).toEqual([{ label: 'flow', count: 1, sampleNames: ['F1'], hasMore: true }]);
    });

    it('gives an item without a usage report no usage lines', () => {
        expect(usageOf(undefined)).toEqual([]);
    });

    describe('a referencing item the user cannot view', () => {
        const blockedResponse = response({
            skipped: [{ id: 2, reason: 'in_use_restricted' }],
            usage: {
                '2': {
                    blocked: true,
                    by_resource_type: [
                        bucket({
                            resource_type: 'flows',
                            visible_count: 2,
                            visible_sample: [
                                { resource_type: 'flows', id: 8, name: 'Billing' },
                                { resource_type: 'flows', id: null, name: 'Payroll' },
                            ],
                        }),
                    ],
                },
            },
        });

        it('names it on the blocked item, marked as one the user has no access to', () => {
            const preview = buildBulkDeletePreview(group([{ id: 2, name: 'Beta' }]), blockedResponse);

            expect(preview.blocked).toEqual([
                {
                    id: 2,
                    name: 'Beta',
                    usage: [
                        { label: 'flows', count: 2, sampleNames: ['Billing', 'Payroll (No access)'], hasMore: false },
                    ],
                },
            ]);
        });
    });
});
