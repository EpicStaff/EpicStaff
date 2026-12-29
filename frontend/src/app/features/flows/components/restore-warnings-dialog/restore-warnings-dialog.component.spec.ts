import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';

import { createFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { RestoreWarning } from '../../models/graph.model';
import { RestoreWarningsDialogComponent, RestoreWarningsDialogData } from './restore-warnings-dialog.component';

// jsdom has no ResizeObserver; app-button's collapse directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const FILE_ACCESS_DROPPED: RestoreWarning = {
    type: 'file_access_dropped',
    path: 'reports/q1.csv',
    actions: ['edit'],
    source: 'Fetch data',
    message: "Dropped edit on 'reports/q1.csv' in 'Fetch data' — you do not hold it",
};

describe('RestoreWarningsDialogComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('shows the message of a dropped file action, and clicking it opens nothing', () => {
        const dialogRef = createFakeDialogRef();
        const data: RestoreWarningsDialogData = { warnings: [FILE_ACCESS_DROPPED] };
        TestBed.configureTestingModule({
            imports: [RestoreWarningsDialogComponent],
            providers: [
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
            ],
        });
        const fixture = TestBed.createComponent(RestoreWarningsDialogComponent);
        fixture.detectChanges();
        const root = fixture.nativeElement as HTMLElement;
        const item = root.querySelector<HTMLElement>('.warning-item')!;

        item.click();

        expect(item.textContent?.trim()).toBe(FILE_ACCESS_DROPPED.message);
        expect(root.querySelector('.warning-item--clickable')).toBeNull();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });
});
