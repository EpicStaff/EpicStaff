import { Component, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode } from '@shared/models';
import { Observable, of, Subject } from 'rxjs';

import { TransferExportService } from '../../../../../../core/services/transfer-export.service';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../../services/notifications';
import { CollectionStatus, CreateCollectionDtoResponse } from '../../../../models/collection.model';
import { CollectionDocument, DisplayedListDocument } from '../../../../models/document.model';
import { CollectionsStorageService } from '../../../../services/collections-storage.service';
import { DocumentsApiService } from '../../../../services/documents-api.service';
import { DocumentsStorageService } from '../../../../services/documents-storage.service';
import { UploadLimitsStorageService } from '../../../../services/upload-limits-storage.service';
import { CollectionBasicsComponent } from './collection-basics/collection-basics.component';
import { CollectionDetailsComponent } from './collection-details.component';
import { CollectionRagsComponent } from './collection-rags/collection-rags.component';

// jsdom has no ResizeObserver; the guidance field only needs it to exist to watch its width.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

function collection(collectionId: number, collectionName: string): CreateCollectionDtoResponse {
    return {
        collection_id: collectionId,
        collection_name: collectionName,
        description: null,
        status: CollectionStatus.COMPLETED,
        document_count: 0,
        rag_configurations: [],
        created_at: '2026-03-12T13:28:23Z',
        updated_at: '2026-03-12T13:28:23Z',
        created_by: null,
        last_edited_by: null,
        last_edited_at: null,
    };
}

function storedDocument(documentId: number, fileName: string, collectionId = 7): CollectionDocument {
    const fileType = fileName.split('.').pop() as CollectionDocument['file_type'];
    return {
        document_id: documentId,
        file_name: fileName,
        file_size: 1024,
        file_type: fileType,
        source_collection: collectionId,
    };
}

/** The RAG list has its own wide set of dependencies and plays no part here. */
@Component({ selector: 'app-collection-details-rags', template: '' })
class RagsStubComponent {
    readonly collection = input.required<CreateCollectionDtoResponse>();
}

interface Page {
    fixture: ComponentFixture<CollectionDetailsComponent>;
    host: HTMLElement;
    selectedCollectionId: ReturnType<typeof signal<number | null>>;
    fullCollections: ReturnType<typeof signal<CreateCollectionDtoResponse[]>>;
    update: ReturnType<typeof vi.fn>;
    exportingIds: ReturnType<typeof signal<ReadonlySet<number>>>;
    exportCollections: ReturnType<typeof vi.fn>;
    /** Collection loads answered by the test; the page shows its spinner until then. */
    loads: Subject<CreateCollectionDtoResponse>[];
    render: () => void;
}

function renderPage(): Page {
    const selectedCollectionId = signal<number | null>(null);
    const fullCollections = signal<CreateCollectionDtoResponse[]>([
        collection(7, 'CoreStack'),
        collection(8, 'Echo Library'),
    ]);
    const documents = signal<CollectionDocument[]>([
        storedDocument(1, 'a.pdf'),
        storedDocument(2, 'b.txt'),
        storedDocument(3, 'c.pdf'),
        storedDocument(4, 'd.pdf', 8),
    ]);
    const loads: Subject<CreateCollectionDtoResponse>[] = [];
    const update = vi.fn(
        (id: number, body: Partial<CreateCollectionDtoResponse>): Observable<CreateCollectionDtoResponse> =>
            of({ ...collection(id, ''), ...body })
    );
    const exportingIds = signal<ReadonlySet<number>>(new Set());
    const exportCollections = vi.fn(() => of(null));
    TestBed.configureTestingModule({
        providers: [
            { provide: PermissionsService, useValue: { can: () => true } },
            { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            { provide: ConfirmationDialogService, useValue: {} },
            { provide: DocumentsApiService, useValue: {} },
            {
                provide: UploadLimitsStorageService,
                useValue: { knowledgeUploadLimitHint: signal(null), maxKnowledgeFileBytes: signal(null) },
            },
            {
                provide: TransferExportService,
                useValue: { exportingCollectionIds: exportingIds, exportCollections },
            },
            {
                provide: CollectionsStorageService,
                useValue: {
                    selectedCollectionId,
                    fullCollections,
                    collections: signal([]),
                    updateCollectionById: update,
                    getFullCollection: () => {
                        const load = new Subject<CreateCollectionDtoResponse>();
                        loads.push(load);
                        return load;
                    },
                },
            },
            {
                provide: DocumentsStorageService,
                useValue: {
                    documents,
                    uploadingDocuments: signal<DisplayedListDocument[]>([]),
                    getDocumentsByCollectionId: () => of(null),
                    isDeleting: () => false,
                    isImporting: () => false,
                },
            },
        ],
    });
    TestBed.overrideComponent(CollectionDetailsComponent, {
        remove: { imports: [CollectionRagsComponent] },
        add: { imports: [RagsStubComponent] },
    });
    const fixture = TestBed.createComponent(CollectionDetailsComponent);
    return {
        fixture,
        host: fixture.nativeElement as HTMLElement,
        selectedCollectionId,
        fullCollections,
        update,
        exportingIds,
        exportCollections,
        loads,
        render: () => fixture.detectChanges(),
    };
}

/** Selects the collection and answers its load, so the page shows it. */
function select(page: Page, collectionId: number): void {
    page.selectedCollectionId.set(collectionId);
    page.render();
    const load = page.loads.at(-1)!;
    load.next(collection(collectionId, ''));
    load.complete();
    page.render();
}

function basicsOf(page: Page): CollectionBasicsComponent {
    return page.fixture.debugElement.query(By.directive(CollectionBasicsComponent))
        .componentInstance as CollectionBasicsComponent;
}

describe('CollectionDetailsComponent export', () => {
    it('passes exporting=true to the Basics panel while the shown collection is in a running export', () => {
        const page = renderPage();
        select(page, 7);
        const basics = basicsOf(page);
        expect(basics.exporting()).toBe(false);

        page.exportingIds.set(new Set([7]));
        page.render();

        expect(basics.exporting()).toBe(true);

        // Another collection's export does not affect this one.
        page.exportingIds.set(new Set([8]));
        page.render();

        expect(basics.exporting()).toBe(false);
    });

    it("starts an export of the shown collection when Basics' exportRequested fires", () => {
        const page = renderPage();
        select(page, 7);

        basicsOf(page).exportRequested.emit();

        expect(page.exportCollections).toHaveBeenCalledExactlyOnceWith([7]);
    });
});

describe('CollectionDetailsComponent collection name autosave', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it('saves a name typed just before switching to the collection that was being edited', () => {
        const page = renderPage();
        select(page, 7);
        const name = page.host.querySelector<HTMLInputElement>('input#col-name')!;
        name.value = 'CoreStack v2';
        name.dispatchEvent(new Event('input'));

        // The next collection is still loading, so the spinner replaces (destroys) the Basics editor.
        page.selectedCollectionId.set(8);
        page.render();

        expect(page.host.querySelector('app-collection-basics')).toBeNull();
        expect(page.update).toHaveBeenCalledExactlyOnceWith(7, { collection_name: 'CoreStack v2' });
    });
});

describe('CollectionDetailsComponent actions follow the collection', () => {
    /** Selects collection 7, cached and loaded with the user's actions on it; the role allows everything. */
    function selectWithActions(page: Page, actions: ActionCode[]): void {
        page.fullCollections.set([{ ...collection(7, 'CoreStack'), entity_actions_allowed: actions }]);
        page.selectedCollectionId.set(7);
        page.render();
        const load = page.loads.at(-1)!;
        load.next({ ...collection(7, 'CoreStack'), entity_actions_allowed: actions });
        load.complete();
        page.render();
    }

    function shown(page: Page, label: string): number {
        return page.host.querySelectorAll(`[aria-label="${label}"]`).length;
    }

    // Adding or removing files and RAGs edits the collection (backend: Edit on it), so the role's Create or Delete
    // decides nothing.
    it.each<[string, ActionCode[], number]>([
        ['with Edit on the collection', [ActionCode.Read, ActionCode.Update], 1],
        ['with only View on the collection', [ActionCode.Read], 0],
    ])('offers creating a RAG, adding a file and removing one only %s', (_case, actions, count) => {
        const page = renderPage();
        selectWithActions(page, actions);

        expect(shown(page, 'Create or update RAG')).toBe(count);
        expect(shown(page, 'Add file')).toBe(count);
        expect(shown(page, 'Remove a.pdf')).toBe(count);
    });
});
