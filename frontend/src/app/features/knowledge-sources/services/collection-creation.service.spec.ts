import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { of, Subject, throwError } from 'rxjs';

import { ToastService } from '../../../services/notifications';
import { CreateCollectionDtoResponse } from '../models/collection.model';
import { StorageImportCandidate } from '../models/document.model';
import { CollectionCreationService } from './collection-creation.service';
import { CollectionsStorageService } from './collections-storage.service';
import { DocumentsStorageService } from './documents-storage.service';

const created = { collection_id: 12 } as CreateCollectionDtoResponse;

function fileList(...files: File[]): FileList {
    return files as unknown as FileList;
}

describe('CollectionCreationService', () => {
    let service: CollectionCreationService;
    let createRequest: Subject<CreateCollectionDtoResponse>;
    let wizardClosed: Subject<void>;
    let dialog: { open: ReturnType<typeof vi.fn> };
    let collectionsStorage: {
        createCollection: ReturnType<typeof vi.fn>;
        setSelectedCollectionId: ReturnType<typeof vi.fn>;
        getFullCollection: ReturnType<typeof vi.fn>;
    };
    let documentsStorage: {
        registerNewCollection: ReturnType<typeof vi.fn>;
        importFromStorage: ReturnType<typeof vi.fn>;
        uploadDocuments: ReturnType<typeof vi.fn>;
    };

    beforeEach(() => {
        createRequest = new Subject();
        wizardClosed = new Subject();
        dialog = { open: vi.fn(() => ({ closed: wizardClosed })) };
        collectionsStorage = {
            createCollection: vi.fn(() => createRequest),
            setSelectedCollectionId: vi.fn(),
            getFullCollection: vi.fn(() => of(null)),
        };
        documentsStorage = {
            registerNewCollection: vi.fn(),
            importFromStorage: vi.fn(() => of(null)),
            uploadDocuments: vi.fn(() => of(undefined)),
        };

        TestBed.configureTestingModule({
            providers: [
                { provide: Dialog, useValue: dialog },
                { provide: CollectionsStorageService, useValue: collectionsStorage },
                { provide: DocumentsStorageService, useValue: documentsStorage },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } },
            ],
        });
        service = TestBed.inject(CollectionCreationService);
    });

    function respond(): void {
        createRequest.next(created);
        createRequest.complete();
    }

    it('starts one creation at a time', () => {
        service.createCollection();
        service.createCollection();

        expect(collectionsStorage.createCollection).toHaveBeenCalledTimes(1);
    });

    it('imports the storage items into the new collection', () => {
        const items: StorageImportCandidate[] = [
            { id: 5, name: 'report.pdf', type: 'file' },
            { id: 6, name: 'raw', type: 'folder' },
        ];

        service.createCollectionFromStorage(items);
        respond();

        expect(documentsStorage.importFromStorage).toHaveBeenCalledWith(12, items);
    });

    it('uploads only the files a collection takes, once per name, into the new collection', () => {
        const notes = new File(['a'], 'notes.md');
        const report = new File(['b'], 'report.pdf');

        service.createCollectionFromFiles(
            fileList(notes, new File(['c'], 'tool.exe'), new File(['d'], 'notes.md'), report)
        );
        respond();

        expect(documentsStorage.uploadDocuments).toHaveBeenCalledWith(12, [notes, report], expect.any(Array));
    });

    it('opens no wizard after a failed create, and lets the next create through', () => {
        collectionsStorage.createCollection.mockReturnValueOnce(throwError(() => new Error('boom')));

        service.createCollection();
        service.createCollection();

        expect(collectionsStorage.createCollection).toHaveBeenCalledTimes(2);
        expect(dialog.open).not.toHaveBeenCalled();
    });

    it.each([
        {
            case: 'no storage item has an id',
            create: (creation: CollectionCreationService) =>
                creation.createCollectionFromStorage([{ id: null, name: 'virtual', type: 'folder' }]),
        },
        {
            case: 'no dropped file is one a collection takes',
            create: (creation: CollectionCreationService) =>
                creation.createCollectionFromFiles(fileList(new File(['c'], 'tool.exe'))),
        },
    ])('creates no collection when $case', ({ create }) => {
        create(service);

        expect(collectionsStorage.createCollection).not.toHaveBeenCalled();
    });
});
