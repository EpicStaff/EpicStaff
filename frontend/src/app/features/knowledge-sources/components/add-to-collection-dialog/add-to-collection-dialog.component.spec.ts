import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { of, Subject } from 'rxjs';

import {
    clickBackdrop,
    createFakeDialogRef,
    FakeDialogRef,
    pressEscape,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CollectionStatus, GetCollectionRequest } from '../../models/collection.model';
import { ImportFromStorageResponse } from '../../models/document.model';
import { CollectionsStorageService } from '../../services/collections-storage.service';
import { DocumentsStorageService } from '../../services/documents-storage.service';
import { AddToCollectionDialogComponent, AddToCollectionDialogData } from './add-to-collection-dialog.component';

const collection: GetCollectionRequest = {
    collection_id: 3,
    collection_name: 'Specs',
    description: null,
    status: CollectionStatus.COMPLETED,
    document_count: 0,
    rag_configurations: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

const data: AddToCollectionDialogData = { items: [{ id: 5, name: 'report.pdf', type: 'file' }] };

describe('AddToCollectionDialogComponent', () => {
    let fixture: ComponentFixture<AddToCollectionDialogComponent>;
    /** The template-facing API is `protected` (§18); tests drive it the way the template does. */
    let component: { selectCollection(value: unknown): void; onSubmit(): void };
    let dialogRef: FakeDialogRef;
    let pendingImport: Subject<ImportFromStorageResponse | null>;
    let documentsStorage: { importFromStorage: ReturnType<typeof vi.fn> };

    beforeEach(() => {
        // jsdom has no ResizeObserver; the shared select/tooltip components need one.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        // As opened from the files page: Esc and the backdrop close the dialog.
        dialogRef = createFakeDialogRef();
        pendingImport = new Subject();
        documentsStorage = { importFromStorage: vi.fn(() => pendingImport) };

        TestBed.configureTestingModule({
            imports: [AddToCollectionDialogComponent],
            providers: [
                { provide: DIALOG_DATA, useValue: data },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DocumentsStorageService, useValue: documentsStorage },
                {
                    provide: CollectionsStorageService,
                    useValue: {
                        collections: signal([collection]),
                        isCollectionsLoaded: signal(true),
                        getCollections: vi.fn(() => of([collection])),
                    },
                },
            ],
        });
        fixture = TestBed.createComponent(AddToCollectionDialogComponent);
        component = fixture.componentInstance as unknown as typeof component;
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    it('imports the dialog items into the selected collection only, and closes with the response', () => {
        component.onSubmit();
        expect(documentsStorage.importFromStorage).not.toHaveBeenCalled();

        const response: ImportFromStorageResponse = { message: 'ok', documents: [], skipped: [] };
        component.selectCollection(3);
        component.onSubmit();
        pendingImport.next(response);
        pendingImport.complete();

        expect(documentsStorage.importFromStorage).toHaveBeenCalledWith(3, data.items);
        expect(dialogRef.close).toHaveBeenCalledWith(response);
    });

    // A dialog closed mid-import would drop the outcome, so ✕, Esc and the backdrop wait for it.
    it('cannot be closed by its close button, Esc or the backdrop while importing, then closes with the response', () => {
        const response: ImportFromStorageResponse = { message: 'ok', documents: [], skipped: [] };
        startImport();

        closeButton().click();
        pressEscape(dialogRef);
        clickBackdrop(dialogRef);
        expect(dialogRef.close).not.toHaveBeenCalled();

        pendingImport.next(response);
        pendingImport.complete();
        expect(dialogRef.close.mock.calls).toEqual([[response]]);
    });

    // On failure the storage service has already shown the error; the user may retry or leave.
    it('stays open after a failed import, and its close button, Esc and the backdrop close it again', () => {
        startImport();

        pendingImport.next(null);
        pendingImport.complete();
        fixture.detectChanges();

        expect(dialogRef.close).not.toHaveBeenCalled();
        pressEscape(dialogRef);
        clickBackdrop(dialogRef);
        closeButton().click();
        expect(dialogRef.close).toHaveBeenCalledTimes(3);
    });

    function startImport(): void {
        component.selectCollection(3);
        component.onSubmit();
        fixture.detectChanges();
    }

    /** The native button inside the shell's close icon button; a click on the host does not reach it. */
    function closeButton(): HTMLButtonElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
            '[data-test="dialog-shell-close-button"] button'
        )!;
    }
});
