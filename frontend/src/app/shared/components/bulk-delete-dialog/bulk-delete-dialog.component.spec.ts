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
                    blocked: [{ id: 3, name: 'G', usage: [] }],
                }),
            ],
            30,
            '2 of 3',
        ],
        [
            'a group with nothing deletable has no recycle bin',
            [
                flowsGroup({ recycleBin: { retentionDays: 7 }, deletable: plainItems(2) }),
                flowsGroup({ blocked: [{ id: 9, name: 'Blocked', usage: [] }] }),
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
            [flowsGroup({ deletable: plainItems(2), blocked: [{ id: 3, name: 'Gamma', usage: [] }] })],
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
                    { id: 1, name: 'Alpha', usage: [] },
                    { id: 2, name: 'Beta', usage: [] },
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
