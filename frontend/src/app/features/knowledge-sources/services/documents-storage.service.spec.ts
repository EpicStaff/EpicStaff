import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { of, Subject, throwError } from 'rxjs';

import { ToastService } from '../../../services/notifications';
import { ImportFromStorageResponse, StorageImportCandidate } from '../models/document.model';
import { CollectionsApiService } from './collections-api.service';
import { CollectionsStorageService } from './collections-storage.service';
import { DocumentsApiService } from './documents-api.service';
import { DocumentsStorageService } from './documents-storage.service';

function candidate(id: number | null): StorageImportCandidate {
    return { id, name: `file-${id}.pdf`, type: 'file' };
}

const IMPORTED: ImportFromStorageResponse = {
    message: 'ok',
    documents: [{ document_id: 9, file_name: 'a.pdf', file_size: 10, file_type: 'pdf', source_collection: 4 }],
    skipped: [],
};

describe('DocumentsStorageService.importFromStorage', () => {
    let service: DocumentsStorageService;
    let documentsApi: { importFromStorage: ReturnType<typeof vi.fn> };

    beforeEach(() => {
        documentsApi = { importFromStorage: vi.fn(() => of(IMPORTED)) };

        TestBed.configureTestingModule({
            providers: [
                { provide: DocumentsApiService, useValue: documentsApi },
                {
                    provide: CollectionsApiService,
                    useValue: { getDocumentsByCollectionId: vi.fn(() => of({ documents: [] })) },
                },
                {
                    provide: CollectionsStorageService,
                    useValue: { getFullCollection: vi.fn(() => of(null)), updateDocumentCount: vi.fn() },
                },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } },
            ],
        });
        service = TestBed.inject(DocumentsStorageService);
    });

    function documentIdsOf(collectionId: number): number[] {
        return service
            .documents()
            .filter((document) => document.source_collection === collectionId)
            .map((document) => document.document_id);
    }

    it('sends only the items with a storage id, and no request when none has one', () => {
        let result: ImportFromStorageResponse | null | undefined;

        service.importFromStorage(4, [candidate(1), candidate(null), candidate(3)]).subscribe();
        service.importFromStorage(4, [candidate(null)]).subscribe((value) => (result = value));

        expect(documentsApi.importFromStorage.mock.calls).toEqual([[4, [1, 3]]]);
        expect(result).toBeNull();
    });

    it('finishes the import after the caller unsubscribes, showing its documents in a just-created collection', () => {
        const pending = new Subject<ImportFromStorageResponse>();
        documentsApi.importFromStorage.mockReturnValue(pending);
        service.registerNewCollection(4);

        const subscription = service.importFromStorage(4, [candidate(1)]).subscribe();
        expect(service.isImporting(4)).toBe(true);
        subscription.unsubscribe();
        pending.next(IMPORTED);
        pending.complete();

        expect(service.isImporting(4)).toBe(false);
        expect(documentIdsOf(4)).toEqual([9]);
    });

    it('does not start a partial cache for a collection whose documents were never fetched', () => {
        service.importFromStorage(4, [candidate(1)]).subscribe();

        expect(documentIdsOf(4)).toEqual([]);
    });

    it('shows documents imported into a fetched, empty collection (e.g. the open one)', () => {
        service.getDocumentsByCollectionId(4).subscribe();

        service.importFromStorage(4, [candidate(1)]).subscribe();

        expect(documentIdsOf(4)).toEqual([9]);
    });

    it('forgets fetched collections on clear', () => {
        service.getDocumentsByCollectionId(4).subscribe();
        service.clear();

        service.importFromStorage(4, [candidate(1)]).subscribe();

        expect(documentIdsOf(4)).toEqual([]);
    });

    it('stays importing until every overlapping import into the same collection has finished', () => {
        const first = new Subject<ImportFromStorageResponse>();
        const second = new Subject<ImportFromStorageResponse>();
        documentsApi.importFromStorage.mockReturnValueOnce(first).mockReturnValueOnce(second);

        service.importFromStorage(4, [candidate(1)]);
        service.importFromStorage(4, [candidate(2)]);

        first.next(IMPORTED);
        first.complete();
        expect(service.isImporting(4)).toBe(true);

        second.next(IMPORTED);
        second.complete();
        expect(service.isImporting(4)).toBe(false);
    });

    it('emits null and is not importing any more after a failed import', () => {
        const pending = new Subject<ImportFromStorageResponse>();
        documentsApi.importFromStorage.mockReturnValue(pending);
        let result: ImportFromStorageResponse | null | undefined;

        service.importFromStorage(4, [candidate(1)]).subscribe((value) => (result = value));
        expect(service.isImporting(4)).toBe(true);
        pending.error(new HttpErrorResponse({ status: 500 }));

        expect(result).toBeNull();
        expect(service.isImporting(4)).toBe(false);
    });
});

describe('DocumentsStorageService.uploadDocuments failure toast', () => {
    let service: DocumentsStorageService;
    let toastError: ReturnType<typeof vi.fn>;
    let documentsApi: { uploadDocuments: ReturnType<typeof vi.fn> };

    beforeEach(() => {
        toastError = vi.fn();
        documentsApi = { uploadDocuments: vi.fn() };

        TestBed.configureTestingModule({
            providers: [
                { provide: DocumentsApiService, useValue: documentsApi },
                { provide: CollectionsApiService, useValue: {} },
                { provide: CollectionsStorageService, useValue: {} },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn(), error: toastError } },
            ],
        });
        service = TestBed.inject(DocumentsStorageService);
    });

    function failUploadWith(error: HttpErrorResponse): string {
        documentsApi.uploadDocuments.mockReturnValue(throwError(() => error));
        service.uploadDocuments(4, [new File(['x'], 'a.txt')]).subscribe();
        expect(toastError).toHaveBeenCalledTimes(1);
        return toastError.mock.calls[0][0];
    }

    it("shows the server's reason for rejecting the upload", () => {
        const shown = failUploadWith(
            new HttpErrorResponse({
                status: 400,
                error: {
                    type: 'validation_error',
                    errors: [{ code: 'upload_rejected', detail: '[0] a.txt: Invalid file type', attr: null }],
                },
            })
        );

        expect(shown).toContain('[0] a.txt: Invalid file type');
    });

    it('shows the generic upload failure when the server gave no reason', () => {
        const shown = failUploadWith(new HttpErrorResponse({ status: 500, error: null }));

        expect(shown).toBe('Failed to upload documents');
    });
});
