import { OverlayContainer } from '@angular/cdk/overlay';
import { TestBed } from '@angular/core/testing';

import { KeyValueTable } from '../../models/key-value-table.model';
import { KeyValueTableListComponent } from './key-value-table-list.component';

const TABLE: KeyValueTable = {
    id: 1,
    name: 'profiles',
    description: '',
    entry_count: 3,
    created_at: '2026-09-24T00:00:00Z',
    updated_at: '2026-09-24T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

describe('KeyValueTableListComponent row menu', () => {
    it.each([
        { canRename: true, canDelete: true, labels: ['Rename', 'View details', 'Delete'] },
        { canRename: true, canDelete: false, labels: ['Rename', 'View details'] },
        { canRename: false, canDelete: true, labels: ['View details', 'Delete'] },
        { canRename: false, canDelete: false, labels: ['View details'] },
    ])('offers $labels with rename $canRename and delete $canDelete', ({ canRename, canDelete, labels }) => {
        const fixture = TestBed.createComponent(KeyValueTableListComponent);
        fixture.componentRef.setInput('tables', [TABLE]);
        fixture.componentRef.setInput('canRename', canRename);
        fixture.componentRef.setInput('canDelete', canDelete);
        fixture.detectChanges();

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('[aria-label="More actions for profiles"]')!
            .click();
        fixture.detectChanges();

        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        const offered = [...overlay.querySelectorAll('[role="menuitem"]')].map((item) => item.textContent?.trim());
        expect(offered).toEqual(labels);
    });
});
