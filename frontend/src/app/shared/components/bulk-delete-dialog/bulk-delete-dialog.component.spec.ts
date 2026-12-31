import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { BulkDeletePreviewGroup, BulkDeletePreviewItem } from '@shared/models';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { provideFakeDialogRef } from '../dialog-shell/testing/fake-dialog-ref';
import { BulkDeleteDialogComponent, BulkDeleteDialogData } from './bulk-delete-dialog.component';

// The confirm `app-button` collapses on overflow and observes its size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

function renderFixture(groups: BulkDeletePreviewGroup[]): ComponentFixture<BulkDeleteDialogComponent> {
    const data: BulkDeleteDialogData = { groups };
    TestBed.configureTestingModule({
        imports: [BulkDeleteDialogComponent],
        providers: [
            // The section chevrons are `app-icon`s, which load their SVG over HTTP.
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: DIALOG_DATA, useValue: data },
            provideFakeDialogRef(),
        ],
    });
    const fixture = TestBed.createComponent(BulkDeleteDialogComponent);
    fixture.detectChanges();
    return fixture;
}

function plainItems(count: number, firstId = 1): BulkDeletePreviewItem[] {
    return Array.from({ length: count }, (_, index) => ({
        id: firstId + index,
        name: `Flow ${firstId + index}`,
        usage: [],
    }));
}

function flowsGroup(overrides: Partial<BulkDeletePreviewGroup>): BulkDeletePreviewGroup {
    return {
        label: { singular: 'flow', plural: 'flows' },
        deletable: [],
        blocked: [],
        notFound: [],
        ...overrides,
    };
}

describe('BulkDeleteDialogComponent', () => {
    // Whether the delete is reversible is decided per group; the dialog must not promise a recycle bin
    // unless every group with something to delete has one.
    // Each case: the recycle-bin retention the summary promises (null: none, the delete is permanent), and the
    // "N of M" count it shows when some items are blocked.
    it.each<[string, BulkDeletePreviewGroup[], number | null, string | null]>([
        [
            'every group is a recycle-bin group',
            [flowsGroup({ recycleBin: { retentionDays: 30 }, deletable: plainItems(2) })],
            30,
            null,
        ],
        [
            'some items are blocked',
            [
                flowsGroup({
                    recycleBin: { retentionDays: 30 },
                    deletable: plainItems(2),
                    blocked: [{ id: 3, name: 'G' }],
                }),
            ],
            30,
            '2 of 3',
        ],
        [
            'a group with nothing deletable has no recycle bin',
            [
                flowsGroup({ recycleBin: { retentionDays: 7 }, deletable: plainItems(2) }),
                flowsGroup({ blocked: [{ id: 9, name: 'Blocked' }] }),
            ],
            7,
            '2 of 3',
        ],
        [
            'a group with deletable items has no recycle bin',
            [
                flowsGroup({ recycleBin: { retentionDays: 30 }, deletable: plainItems(1) }),
                flowsGroup({ deletable: plainItems(1, 10) }),
            ],
            null,
            null,
        ],
        [
            'deletion is permanent and some items are blocked',
            [flowsGroup({ deletable: plainItems(2), blocked: [{ id: 3, name: 'Gamma' }] })],
            null,
            '2 of 3',
        ],
    ])('summarises the consequence when %s', (_case, groups, retentionDays, counts) => {
        const element = renderFixture(groups).nativeElement as HTMLElement;
        const summary = element.querySelector('.summary-message')?.textContent?.trim() ?? '';

        expect(summary).not.toBe('');
        if (retentionDays === null) {
            expect(summary).not.toMatch(/\d+ days/);
        } else {
            expect(summary).toContain(`${retentionDays} days`);
        }
        if (counts === null) {
            expect(summary).not.toMatch(/\d+ of \d+/);
        } else {
            expect(summary).toContain(counts);
        }
    });

    describe('what happens where the deleted items are used', () => {
        const IN_USE: BulkDeletePreviewItem[] = [
            { id: 1, name: 'Main', usage: [{ label: 'Agents', count: 1, sampleNames: ['Writer'], hasMore: false }] },
        ];
        const configs = (deletable: BulkDeletePreviewItem[]): BulkDeletePreviewGroup =>
            flowsGroup({
                label: { singular: 'LLM config', plural: 'LLM configs' },
                recycleBin: { retentionDays: 30, keepsLinks: true },
                deletable,
            });
        const flows = (deletable: BulkDeletePreviewItem[]): BulkDeletePreviewGroup =>
            flowsGroup({ recycleBin: { retentionDays: 30 }, deletable });

        // `restorable`: the links come back with a restore, else they are removed. `named`: the groups a banner names;
        // it names none when it holds for every item in use.
        it.each<[string, BulkDeletePreviewGroup[], { restorable: boolean; named: string[] }[]]>([
            [
                'apart, each for its own items, when some links are kept and others removed',
                [configs(IN_USE), flows(IN_USE)],
                [
                    { restorable: false, named: ['flows'] },
                    { restorable: true, named: ['LLM configs'] },
                ],
            ],
            [
                'as kept when only items that keep them are in use',
                [configs(IN_USE), flows(plainItems(1))],
                [{ restorable: true, named: [] }],
            ],
            [
                'as removed when only items that lose them are in use',
                [configs(plainItems(1)), flows(IN_USE)],
                [{ restorable: false, named: [] }],
            ],
            ['not at all when nothing is in use', [configs(plainItems(1)), flows(plainItems(1))], []],
        ])('announces the links %s', (_case, groups, expected) => {
            const element = renderFixture(groups).nativeElement as HTMLElement;

            const banners = Array.from(element.querySelectorAll('.usage-banner'), (banner) => banner.textContent!);
            expect(
                banners.map((text) => ({
                    restorable: /restore/i.test(text),
                    named: ['flows', 'LLM configs'].filter((name) => text.includes(name)),
                }))
            ).toEqual(expected);
        });
    });

    it('confirms the delete only from Delete, and Cancel declines it', () => {
        const fixture = renderFixture([flowsGroup({ deletable: plainItems(2) })]);
        const element = fixture.nativeElement as HTMLElement;
        const dialogRef = TestBed.inject(DialogRef);

        element.querySelector('app-button.confirm-button')!.querySelector('button')!.click();
        element.querySelector<HTMLButtonElement>('.cancel-button')!.click();

        expect(dialogRef.close).toHaveBeenNthCalledWith(1, true);
        expect(dialogRef.close).toHaveBeenNthCalledWith(2, false);
    });

    it('lists the blocked items and offers no Delete when every item is blocked; Close declines', () => {
        const fixture = renderFixture([
            flowsGroup({
                blocked: [
                    { id: 1, name: 'Alpha' },
                    { id: 2, name: 'Beta' },
                ],
            }),
        ]);
        const element = fixture.nativeElement as HTMLElement;

        const listed = Array.from(element.querySelectorAll('section.breakdown .breakdown-list > .item .item-name'));
        expect(listed.map((name) => name.textContent?.trim())).toEqual(['Alpha', 'Beta']);
        const footerButtons = Array.from(element.querySelectorAll<HTMLButtonElement>('footer button'));
        expect(footerButtons.map((button) => button.textContent?.trim())).toEqual(['Close']);
        footerButtons[0].click();
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(false);
    });
});
