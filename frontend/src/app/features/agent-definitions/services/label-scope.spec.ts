import { TestBed } from '@angular/core/testing';
import { LabelColor } from '@shared/models';
import { Subject } from 'rxjs';

import { LabelledItem, UNLABELED_FILTER_VALUE } from './label-scope';
import {
    ENTERPRISE,
    labelDto as label,
    LabelScopeHarness,
    labelScopeHarness as setup,
    SALES,
    SUPPORT,
} from './label-scope.testing';

type Setup = LabelScopeHarness;

const labelsOf = (items: Setup['items'], key: string) => items().find((item) => item.key === key)?.labelIds;
const answer = (reply: Subject<unknown>) => {
    reply.next({});
    reply.complete();
};

describe('LabelScope', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    describe('label edits', () => {
        it('shows a new label at once under a temporary id, then under the server id', () => {
            const { scope, api } = setup([]);

            const { tempId } = scope.createLabel(' Renewals ', LabelColor.Default, SALES);

            expect(tempId).toBeLessThan(0);
            expect(scope.rowsById().get(tempId)?.path).toBe('Sales / Renewals');
            expect(api.createBodies).toEqual([
                { name: 'Renewals', parent: SALES, metadata: { color: LabelColor.Default } },
            ]);

            api.created.next(label(40, 'Renewals', SALES));

            expect(scope.rowsById().has(tempId)).toBe(false);
            expect(scope.rowsById().get(40)?.path).toBe('Sales / Renewals');
        });

        it('takes a refused new label back out and tells the user', () => {
            const { scope, api, toast } = setup([]);
            const { tempId } = scope.createLabel('Renewals', LabelColor.Default);

            api.created.error(new Error('refused'));

            expect(scope.rowsById().has(tempId)).toBe(false);
            expect(toast.error).toHaveBeenCalledTimes(1);
        });

        it('saves an item ticked with a label still being created under the server id', () => {
            const { scope, api, saves } = setup([{ key: '7', labelIds: [] }]);
            const { tempId } = scope.createLabel('Renewals', LabelColor.Default);

            scope.setLabel(['7'], tempId, true);
            api.created.next(label(40, 'Renewals'));
            vi.advanceTimersByTime(300);

            expect(saves.map(({ key, labelIds }) => [key, labelIds])).toEqual([['7', [40]]]);
        });

        it('shows a rename at once and puts the old name back when the server refuses', () => {
            const { scope, api, toast } = setup([]);

            scope.updateLabel(SUPPORT, 'Helpdesk', LabelColor.Default);
            expect(scope.rowsById().get(SUPPORT)?.name).toBe('Helpdesk');

            api.patched.error(new Error('refused'));

            expect(scope.rowsById().get(SUPPORT)?.name).toBe('Support');
            expect(toast.error).toHaveBeenCalledTimes(1);
        });

        it('hides a deleted label with its child labels, then takes them off the items and the filter', () => {
            const { scope, api, items } = setup([
                { key: '7', labelIds: [ENTERPRISE, SUPPORT] },
                { key: '8', labelIds: [SUPPORT] },
            ]);
            scope.filter.set([String(ENTERPRISE)]);

            scope.deleteLabel(SALES);
            expect(scope.rows().map((row) => row.id)).toEqual([SUPPORT]);

            api.deleted.next();

            expect(labelsOf(items, '7')).toEqual([SUPPORT]);
            expect(labelsOf(items, '8')).toEqual([SUPPORT]);
            expect(scope.filter()).toEqual([]);
        });

        it('deletes the child labels of a renamed label with it', () => {
            const { scope, api } = setup([]);
            scope.updateLabel(SALES, 'Revenue', LabelColor.Default);
            api.patched.next(label(SALES, 'Revenue'));

            scope.deleteLabel(SALES);
            api.deleted.next();

            expect(scope.rows().map((row) => row.id)).toEqual([SUPPORT]);
        });

        it('shows a label whose delete was refused again, on its items', () => {
            const { scope, api, items, toast } = setup([{ key: '7', labelIds: [ENTERPRISE] }]);

            scope.deleteLabel(SALES);
            api.deleted.error(new Error('refused'));

            expect(scope.rows().map((row) => row.id)).toEqual([SALES, ENTERPRISE, SUPPORT]);
            expect(labelsOf(items, '7')).toEqual([ENTERPRISE]);
            expect(toast.error).toHaveBeenCalledTimes(1);
        });
    });

    describe('item label saves', () => {
        it('shows changes at once and saves each item once, with its last list, 300 ms after the last change', () => {
            const { scope, items, saves } = setup([
                { key: '7', labelIds: [SUPPORT] },
                { key: '8', labelIds: [] },
            ]);

            scope.setLabel(['7', '8'], SALES, true);
            vi.advanceTimersByTime(200);
            scope.setLabel(['7'], SUPPORT, false);

            expect(labelsOf(items, '7')).toEqual([SALES]);
            expect(labelsOf(items, '8')).toEqual([SALES]);
            vi.advanceTimersByTime(299);
            expect(saves).toEqual([]);

            vi.advanceTimersByTime(1);

            expect(saves.map(({ key, labelIds }) => [key, labelIds])).toEqual([
                ['7', [SALES]],
                ['8', [SALES]],
            ]);
        });

        it('sends a change made while a batch is saved only after it, and the newer list wins', () => {
            const { scope, items, saves } = setup([{ key: '7', labelIds: [] }]);
            scope.setLabel(['7'], SALES, true);
            vi.advanceTimersByTime(300);

            scope.setLabel(['7'], SUPPORT, true);
            vi.advanceTimersByTime(300);
            // Sent beside the first, the two lists could reach the server in either order.
            expect(saves.map(({ labelIds }) => labelIds)).toEqual([[SALES]]);

            answer(saves[0].reply);
            expect(labelsOf(items, '7')).toEqual([SALES, SUPPORT]);
            expect(saves.map(({ labelIds }) => labelIds)).toEqual([[SALES], [SALES, SUPPORT]]);

            answer(saves[1].reply);
            expect(labelsOf(items, '7')).toEqual([SALES, SUPPORT]);
        });

        it('sends a change still waiting for its quiet time when the page is left', () => {
            const { scope, saves } = setup([{ key: '7', labelIds: [] }]);
            scope.setLabel(['7'], SALES, true);

            TestBed.resetTestingModule();

            expect(saves.map(({ key, labelIds }) => [key, labelIds])).toEqual([['7', [SALES]]]);
        });

        it('reports an item unsaved from its label change until the server has its last list', () => {
            const { scope, saves } = setup([
                { key: '7', labelIds: [] },
                { key: '8', labelIds: [] },
            ]);

            scope.setLabel(['7'], SALES, true);
            expect(scope.hasUnsavedChange('7')).toBe(true);
            vi.advanceTimersByTime(300);
            expect(scope.hasUnsavedChange('7')).toBe(true);
            scope.setLabel(['7'], SUPPORT, true);
            vi.advanceTimersByTime(300);
            answer(saves[0].reply);
            expect(scope.hasUnsavedChange('7')).toBe(true);
            answer(saves[1].reply);

            expect(scope.hasUnsavedChange('7')).toBe(false);
            expect(scope.hasUnsavedChange('8')).toBe(false);
        });

        it('keeps at most 6 saves in flight', () => {
            const keys = ['1', '2', '3', '4', '5', '6', '7', '8'];
            const { scope, saves } = setup(keys.map((key) => ({ key, labelIds: [] })));

            scope.setLabel(keys, SUPPORT, true);
            vi.advanceTimersByTime(300);
            expect(saves).toHaveLength(6);

            answer(saves[0].reply);

            expect(saves).toHaveLength(7);
        });

        it('puts failed items back as they were, with one toast for all of them', () => {
            const { scope, items, saves, toast } = setup([
                { key: '7', labelIds: [SUPPORT] },
                { key: '8', labelIds: [] },
                { key: '9', labelIds: [] },
            ]);

            scope.setLabel(['7', '8', '9'], SALES, true);
            vi.advanceTimersByTime(300);
            saves[0].reply.error(new Error('refused'));
            saves[1].reply.error(new Error('refused'));
            answer(saves[2].reply);

            expect(labelsOf(items, '7')).toEqual([SUPPORT]);
            expect(labelsOf(items, '8')).toEqual([]);
            expect(labelsOf(items, '9')).toEqual([SALES]);
            expect(toast.error).toHaveBeenCalledTimes(1);
            expect(toast.error.mock.calls[0][0]).toContain('2 agents');
        });
    });

    describe('filter', () => {
        const items: LabelledItem[] = [
            { key: 'enterprise', labelIds: [ENTERPRISE] },
            { key: 'sales', labelIds: [SALES] },
            { key: 'support', labelIds: [SUPPORT] },
            { key: 'enterprise+support', labelIds: [ENTERPRISE, SUPPORT] },
            { key: 'none', labelIds: [] },
        ];

        it.each([
            [
                'nothing ticked lets every item through',
                [],
                ['enterprise', 'sales', 'support', 'enterprise+support', 'none'],
            ],
            [
                'a parent label includes its child labels',
                [String(SALES)],
                ['enterprise', 'sales', 'enterprise+support'],
            ],
            ['a child label matches only itself', [String(ENTERPRISE)], ['enterprise', 'enterprise+support']],
            ['an item must carry every ticked label', [String(ENTERPRISE), String(SUPPORT)], ['enterprise+support']],
            [
                'a ticked parent label is met by a child label, with the other ticked labels still required',
                [String(SALES), String(SUPPORT)],
                ['enterprise+support'],
            ],
            ['Unlabeled matches items with no labels', [UNLABELED_FILTER_VALUE], ['none']],
        ])('%s', (_case, ticked, expected) => {
            const { scope } = setup(items);

            scope.filter.set(ticked);

            const matches = scope.matches();
            expect(items.filter((item) => matches(item.labelIds)).map((item) => item.key)).toEqual(expected);
        });
    });
});
