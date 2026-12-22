import { OverlayContainer } from '@angular/cdk/overlay';
import { TestBed } from '@angular/core/testing';

import { UnsavedChangesDialogData } from './unsaved-changes-dialog.component';
import { UnsavedChangesDialogService, UnsavedChangesResult } from './unsaved-changes-dialog.service';

const DATA: UnsavedChangesDialogData = {
    title: 'Unsaved Changes',
    message: 'You have unsaved changes.',
    saveText: 'Save & Leave',
    dontSaveText: 'Discard & Leave',
    cancelText: 'Keep Editing',
};

/** Opens the dialog the way callers do and records how it closes. */
function open(data: UnsavedChangesDialogData): { overlay: HTMLElement; results: UnsavedChangesResult[] } {
    const results: UnsavedChangesResult[] = [];
    TestBed.inject(UnsavedChangesDialogService)
        .confirm(data)
        .subscribe((result) => results.push(result));
    TestBed.tick();
    return { overlay: TestBed.inject(OverlayContainer).getContainerElement(), results };
}

/** jsdom has no ResizeObserver, which the dialog's buttons use to collapse their labels. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

function pressEnter(overlay: HTMLElement): void {
    // The newest dialog, in case a closed one is still detaching.
    const container = [...overlay.querySelectorAll<HTMLElement>('.dialog-container')].at(-1)!;
    container.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    TestBed.tick();
}

describe('UnsavedChangesDialogComponent Enter key', () => {
    it('saves on Enter, but leaves the dialog open when there is no Save to take', () => {
        const withSave = open(DATA);
        pressEnter(withSave.overlay);
        expect(withSave.results).toEqual(['save']);

        const withoutSave = open({ ...DATA, showSave: false });
        pressEnter(withoutSave.overlay);
        expect(withoutSave.results).toEqual([]);
        expect(withoutSave.overlay.querySelector('.dialog-container')).not.toBeNull();
    });
});
