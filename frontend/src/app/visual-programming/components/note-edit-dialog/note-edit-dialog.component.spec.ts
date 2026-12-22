import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { AuthorshipFooterComponent } from '@shared/components';
import { Subject } from 'rxjs';

import { GraphNoteModel } from '../../core/models/node.model';
import { NoteEditDialogComponent, NoteEditDialogData } from './note-edit-dialog.component';

// jsdom has no ResizeObserver; the overflow tooltip on the dialog title only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface DialogRefFake {
    close: ReturnType<typeof vi.fn>;
    disableClose: boolean;
    keydownEvents: Subject<KeyboardEvent>;
    backdropClick: Subject<MouseEvent>;
}

describe('NoteEditDialogComponent closing', () => {
    let fixture: ComponentFixture<NoteEditDialogComponent>;
    let dialogRef: DialogRefFake;

    function open(readonly: boolean): void {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = {
            close: vi.fn(),
            disableClose: false,
            keydownEvents: new Subject(),
            backdropClick: new Subject(),
        };
        const data: NoteEditDialogData = {
            node: { data: { content: 'Call the supplier' } } as unknown as GraphNoteModel,
            authorship: { created_by: null, created_at: null, last_edited_by: null, last_edited_at: null },
            readonly,
        };
        TestBed.configureTestingModule({
            imports: [NoteEditDialogComponent],
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: data },
            ],
        });
        // Who wrote the note plays no part in closing it.
        TestBed.overrideComponent(NoteEditDialogComponent, {
            remove: { imports: [AuthorshipFooterComponent] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        fixture = TestBed.createComponent(NoteEditDialogComponent);
        fixture.detectChanges();
    }

    afterEach(() => vi.unstubAllGlobals());

    function typeNote(text: string): void {
        const textarea = (fixture.nativeElement as HTMLElement).querySelector<HTMLTextAreaElement>(
            '[data-test="note-edit-text-input"]'
        )!;
        textarea.value = text;
        textarea.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    const closings: [string, () => void][] = [
        [
            'the close button',
            () =>
                (fixture.nativeElement as HTMLElement)
                    .querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!
                    .click(),
        ],
        [
            'Escape',
            () => dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })),
        ],
        [
            'Ctrl+S',
            () =>
                dialogRef.keydownEvents.next(
                    new KeyboardEvent('keydown', { key: 's', code: 'KeyS', ctrlKey: true, cancelable: true })
                ),
        ],
    ];

    // Closing is how a note is saved: the editor writes back the content it is handed.
    it.each(closings)('closes with the typed text on %s', (_case, close) => {
        open(false);
        typeNote('Call the supplier on Monday');

        close();

        expect(dialogRef.close.mock.calls).toEqual([[{ content: 'Call the supplier on Monday' }]]);
    });

    it.each(closings)('closes a read-only note with nothing to save on %s', (_case, close) => {
        open(true);

        close();

        expect(dialogRef.close.mock.calls).toEqual([[undefined]]);
    });

    it('stays open on a backdrop click, so a stray click keeps the note', () => {
        open(false);

        dialogRef.backdropClick.next(new MouseEvent('click'));

        expect(dialogRef.disableClose).toBe(true);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });
});
