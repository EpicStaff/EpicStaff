// Pins the confirm-before-indexing guard: the dialog answers true only from its confirm button.
// The close button closes with no result; the service turns that into 'close' (its own spec).
// Component layer, driven through the DOM with a stub DialogRef.
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import {
    clickBackdrop,
    closeResults,
    createFakeDialogRef,
    pressEscape,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { IndexingDocumentInfo } from '../../models/rag-configuration';
import { IndexingConfirmationDialogComponent } from './indexing-confirmation-dialog.component';

const NEW_FILE: IndexingDocumentInfo = { configId: 1, fileName: 'new.pdf', wasIndexed: false };

/** `app-button` watches its own size; jsdom has no ResizeObserver. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('IndexingConfirmationDialogComponent', () => {
    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it('closes with true only from the confirm button: false from Cancel, nothing from the close button', () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        const dialogRef = createFakeDialogRef();
        TestBed.configureTestingModule({
            imports: [IndexingConfirmationDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: DIALOG_DATA,
                    useValue: {
                        documents: [NEW_FILE],
                        ragType: 'naive',
                        embedderName: 'text-embedding-3-small',
                        llmName: null,
                    },
                },
                { provide: DialogRef, useValue: dialogRef },
            ],
        });
        const fixture = TestBed.createComponent(IndexingConfirmationDialogComponent);
        fixture.detectChanges();
        const buttons = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('app-button button'));
        const button = (label: string): HTMLElement =>
            buttons.find((element) => element.textContent?.trim() === label) as HTMLElement;

        button('Start Indexing').click();
        button('Cancel').click();
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!
            .click();

        expect(dialogRef.close.mock.calls).toEqual([[true], [false], [undefined]]);
    });

    // The knowledge tour points at this dialog: a stray click must not dismiss it, Esc may.
    it('closes with nothing on Esc and stays open on a backdrop click', () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        const dialogRef = createFakeDialogRef();
        TestBed.configureTestingModule({
            imports: [IndexingConfirmationDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: DIALOG_DATA,
                    useValue: { documents: [NEW_FILE], ragType: 'naive', embedderName: null, llmName: null },
                },
                { provide: DialogRef, useValue: dialogRef },
            ],
        });
        TestBed.createComponent(IndexingConfirmationDialogComponent).detectChanges();

        clickBackdrop(dialogRef);
        expect(dialogRef.close).not.toHaveBeenCalled();

        pressEscape(dialogRef);
        expect(closeResults(dialogRef.close)).toEqual([undefined]);
    });
});
