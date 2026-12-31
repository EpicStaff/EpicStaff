// Drives the collection wizard through its DOM: the steps are stand-ins (except where a test renders the real
// "Select RAG" over HttpTestingController), the RAG strategy is a fake, and the collection cache is the real
// CollectionsStorageService over a faked API.
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, forwardRef, input, model, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { Observable, of, Subject, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { RagType } from '../../models/base-rag.model';
import { CollectionStatus, CreateCollectionDtoResponse } from '../../models/collection.model';
import { DisplayedListDocument } from '../../models/document.model';
import { CollectionDetailsNaiveRag } from '../../models/naive-rag.model';
import { CollectionsApiService } from '../../services/collections-api.service';
import { CollectionsStorageService } from '../../services/collections-storage.service';
import { DocumentsStorageService } from '../../services/documents-storage.service';
import { IndexingConfirmationDialogService } from '../../services/indexing-confirmation-dialog.service';
import { RagDeleteRegistryService } from '../../services/rag-delete-registry.service';
import { StepSelectRagComponent } from './components/steps/step-select-rag/step-select-rag.component';
import { StepUploadFilesComponent } from './components/steps/step-upload-files/step-upload-files.component';
import { CreateCollectionDialogComponent } from './create-collection-dialog.component';
import { RagCreationStrategy } from './factory/interfaces/rag-creation-strategy.interface';
import { RagStrategyFactory } from './factory/rag-creation.factory';

const RAG_ID = 11;
const TIMESTAMPS = { created_at: '2026-03-12T13:28:23Z', updated_at: '2026-03-12T13:28:23Z' };
const COLLECTION: CreateCollectionDtoResponse = {
    ...TIMESTAMPS,
    collection_id: 1,
    collection_name: 'Docs',
    description: '',
    status: CollectionStatus.COMPLETED,
    document_count: 1,
    rag_configurations: [],
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};
// The RAG "Select RAG" creates; the server lists it only from then on.
const NAIVE_RAG: CollectionDetailsNaiveRag = {
    ...TIMESTAMPS,
    chunks_count: 0,
    document_configs_count: 1,
    embedder_id: 5,
    embedder_name: 'Small embedder',
    embeddings_count: 0,
    indexing_document_config_ids: [],
    is_ready_for_indexing: true,
    message: null,
    rag_id: RAG_ID,
    rag_type: 'naive',
    status: 'new',
    indexing_usage: {},
};
const FILE = { configId: 7, fileName: 'a.pdf', wasIndexed: false };
const VALID_DOCUMENT: DisplayedListDocument = {
    document_id: 1,
    file_name: 'a.pdf',
    file_size: 10,
    source_collection: 1,
    isValidType: true,
    isValidSize: true,
    isNonEmpty: true,
};
/** Loading the collection again after the create has a built-in delay. */
const RELOAD_DELAY_MS = 300;

/** What the upload step answers when the dialog asks to leave it (an unsaved document edit). */
let leaveAnswer = true;

/** Stands in for the upload step (file picker, uploads): "Add file" selects one valid document. */
@Component({
    selector: 'app-step-upload-files',
    // Found by the dialog's query for the real step.
    providers: [{ provide: StepUploadFilesComponent, useExisting: forwardRef(() => StepUploadFilesStubComponent) }],
    template: `<button
        type="button"
        (click)="documents.set([document])"
    >
        Add file
    </button>`,
})
class StepUploadFilesStubComponent {
    readonly collection = input<unknown>();
    readonly initialDocumentId = input<number | undefined>();
    readonly documents = model<DisplayedListDocument[]>([]);
    readonly document = VALID_DOCUMENT;
    confirmLeave(): Observable<boolean> {
        return of(leaveAnswer);
    }
}

/** Stands in for the RAG picker (model lists, selects): one button per RAG type, one that picks the models. */
@Component({
    selector: 'app-step-select-rag',
    template: `
        <button
            type="button"
            (click)="selectedRag.set('graph')"
        >
            Graph RAG
        </button>
        <button
            type="button"
            (click)="selectedRag.set('naive')"
        >
            Naive RAG
        </button>
        <button
            type="button"
            (click)="selectedEmbedder.set(5); selectedLLM.set(3)"
        >
            Pick models
        </button>
    `,
})
class StepSelectRagStubComponent {
    readonly collection = input<unknown>();
    readonly selectedRag = model<RagType | null>(null);
    readonly selectedEmbedder = model<number | null>(null);
    readonly selectedLLM = model<number | null>(null);
}

/** The configuration form the strategy hands the Configure step: one file to index. */
@Component({ selector: 'app-configuration-stub', template: 'Configuration form' })
class ConfigurationStubComponent {
    getConfigurationData(): object {
        return {};
    }
    getIndexingDocuments(): (typeof FILE)[] {
        return [FILE];
    }
}

// jsdom has no ResizeObserver; the shared overflow directives in the dialog header only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface RenderOptions {
    created$?: Observable<boolean>;
    confirmationAnswer?: ConfirmationResult;
    /** Opens the wizard of an existing collection ("Update RAG in Collection"). */
    isUpdate?: boolean;
    /** Renders the real "Select RAG" step; its model lists are served by the HttpTestingController. */
    realSelectRagStep?: boolean;
}

let fixture: ComponentFixture<CreateCollectionDialogComponent>;
let createRag: Mock<RagCreationStrategy['create']>;
let startIndexing: Mock<RagCreationStrategy['startIndexing']>;
let confirmIndexing: Mock<IndexingConfirmationDialogService['confirm']>;
let closeDialog: Mock<() => void>;

function render({
    created$ = of(true),
    confirmationAnswer = false,
    isUpdate = false,
    realSelectRagStep = false,
}: RenderOptions = {}): void {
    createRag = vi.fn<RagCreationStrategy['create']>(() => created$);
    startIndexing = vi.fn<RagCreationStrategy['startIndexing']>(() => of(true));
    confirmIndexing = vi.fn<IndexingConfirmationDialogService['confirm']>(() => of(confirmationAnswer));
    closeDialog = vi.fn<() => void>();
    const strategy: RagCreationStrategy = {
        canIndex: signal(true),
        isIndexing: signal(false),
        create: createRag,
        getRagId: () => RAG_ID,
        startIndexing,
        stopIndexing: () => of(true),
        getConfigurationComponent: () => ConfigurationStubComponent,
        getConfigurationInputs: () => ({}),
        dispose: () => undefined,
    };
    TestBed.configureTestingModule({
        imports: [CreateCollectionDialogComponent],
        providers: [
            { provide: DIALOG_DATA, useValue: { collection_id: 1, isUpdate } },
            {
                provide: DialogRef,
                useValue: { ...createFakeDialogRef(), close: closeDialog },
            },
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: RagStrategyFactory, useValue: { create: () => strategy } },
            {
                provide: CollectionsApiService,
                useValue: { getCollectionById: () => of({ ...COLLECTION, rag_configurations: [NAIVE_RAG] }) },
            },
            { provide: ToastService, useValue: { error: vi.fn(), success: vi.fn() } },
            { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
            { provide: IndexingConfirmationDialogService, useValue: { confirm: confirmIndexing } },
            { provide: RagDeleteRegistryService, useValue: {} },
            { provide: PermissionsService, useValue: { can: () => true } },
        ],
    });
    TestBed.overrideComponent(
        CreateCollectionDialogComponent,
        realSelectRagStep
            ? { remove: { imports: [StepUploadFilesComponent] }, add: { imports: [StepUploadFilesStubComponent] } }
            : {
                  remove: { imports: [StepUploadFilesComponent, StepSelectRagComponent] },
                  add: { imports: [StepUploadFilesStubComponent, StepSelectRagStubComponent] },
              }
    );
    // The collection as the wizard found it, before any RAG.
    TestBed.inject(CollectionsStorageService).updateOrCreateCollectionInCache(COLLECTION);
    fixture = TestBed.createComponent(CreateCollectionDialogComponent);
    fixture.detectChanges();
}

function host(): HTMLElement {
    return fixture.nativeElement as HTMLElement;
}

function buttonLabelled(text: string): HTMLButtonElement {
    const button = Array.from(host().querySelectorAll('button')).find(
        (candidate) => candidate.textContent?.trim() === text
    );
    expect(button, `button "${text}"`).toBeDefined();
    return button!;
}

function clickButton(text: string): void {
    buttonLabelled(text).click();
    fixture.detectChanges();
}

/** Upload a file, then pick the RAG type and models on "Select RAG"; `proceed` also clicks Next to Configure. */
function walkToSelectRag(ragButton: string, proceed: boolean): void {
    clickButton('Add file');
    clickButton('Next');
    clickButton(ragButton);
    clickButton('Pick models');
    if (proceed) {
        clickButton('Next');
        vi.advanceTimersByTime(RELOAD_DELAY_MS);
        fixture.detectChanges();
    }
}

beforeEach(() => {
    leaveAnswer = true;
    vi.useFakeTimers();
    vi.stubGlobal('ResizeObserver', ResizeObserverStub);
});
afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
});

describe('CreateCollectionDialogComponent creating the RAG', () => {
    it('creates the RAG once while the first Next is pending, then moves to Configure', () => {
        const pending = new Subject<boolean>();
        render({ created$: pending });
        walkToSelectRag('Naive RAG', false);

        clickButton('Next');
        clickButton('Next');

        expect(createRag).toHaveBeenCalledOnce();
        expect(buttonLabelled('Next').disabled).toBe(true);

        pending.next(true);
        pending.complete();
        vi.advanceTimersByTime(RELOAD_DELAY_MS);
        fixture.detectChanges();
        expect(buttonLabelled('Index selected')).toBeDefined();
    });
});

describe('CreateCollectionDialogComponent indexing confirmation', () => {
    it.each<[ConfirmationResult, number]>([
        [true, 1],
        [false, 0],
        ['close', 0],
    ])('starts indexing only when the confirmation answers true (answer %s)', (answer, startCount) => {
        render({ confirmationAnswer: answer });
        walkToSelectRag('Naive RAG', true);

        clickButton('Index selected');

        expect(startIndexing).toHaveBeenCalledTimes(startCount);
    });

    it('says in a toast why indexing was refused when the configuration cannot show the error', () => {
        const refusal = new HttpErrorResponse({
            status: 400,
            error: {
                type: 'validation_error',
                errors: [{ code: 'invalid', detail: 'Unknown document.', attr: 'document_ids', context: null }],
            },
        });
        render({ confirmationAnswer: true });
        startIndexing.mockReturnValue(throwError(() => refusal));
        walkToSelectRag('Naive RAG', true);

        clickButton('Index selected');

        const toastError = vi.mocked(TestBed.inject(ToastService).error);
        expect(toastError).toHaveBeenCalledOnce();
        const [message, , , options] = toastError.mock.calls[0];
        expect(message).toBe('document_ids: Unknown document.');
        expect(options?.fullText ?? false).toBe(false);
    });
});

describe('CreateCollectionDialogComponent an unsaved document edit on the upload step', () => {
    it('closes the dialog only once the user drops the edit', () => {
        render();
        const close = (): void => {
            host().querySelector<HTMLButtonElement>('button[aria-label="Close"]')!.click();
            fixture.detectChanges();
        };

        leaveAnswer = false;
        close();
        expect(closeDialog).not.toHaveBeenCalled();

        leaveAnswer = true;
        close();
        expect(closeDialog).toHaveBeenCalled();
    });

    it('stays on the upload step when the user keeps editing', () => {
        render();
        clickButton('Add file');
        leaveAnswer = false;

        clickButton('Next');

        expect(host().querySelector('app-step-upload-files')).not.toBeNull();
        expect(host().querySelector('app-step-select-rag')).toBeNull();
    });
});

describe('CreateCollectionDialogComponent the Embedder on "Select RAG"', () => {
    const DEFAULT_EMBEDDER_ID = 6;

    afterEach(() => {
        const backend = TestBed.inject(HttpTestingController);
        // The Embedder asks for the names of binned configs, which these tests are not about.
        backend.match((request) => request.url === '/api/embedding-configs/recycle-bin/');
        backend.verify();
    });

    function page<T>(results: T[]): object {
        return { count: results.length, next: null, previous: null, results };
    }

    /** Opens "Select RAG", serves its embedding list and every defaults request; returns how many there were. */
    function openSelectRag(): number {
        clickButton('Add file');
        clickButton('Next');
        const backend = TestBed.inject(HttpTestingController);
        backend.expectOne({ method: 'GET', url: '/api/embedding-configs/?limit=1000' }).flush(
            page([
                { id: 5, custom_name: 'Small embedder', model_name: 'text-embedding-3-small', provider: 'openai' },
                {
                    id: DEFAULT_EMBEDDER_ID,
                    custom_name: 'Large embedder',
                    model_name: 'text-embedding-3-large',
                    provider: 'openai',
                },
            ])
        );
        const defaultsRequests = backend.match({ method: 'GET', url: '/api/default-models/' });
        for (const request of defaultsRequests) {
            request.flush({
                id: 1,
                agent_llm_config: null,
                flow_assistant_llm_config: null,
                cdt_llm_config: null,
                embedding_config: DEFAULT_EMBEDDER_ID,
            });
        }
        fixture.detectChanges();
        return defaultsRequests.length;
    }

    it.each([
        ['a new collection', false],
        ['"Update RAG in Collection"', true],
    ])('the wizard of %s asks for the defaults once and preselects the default embedder', async (_wizard, isUpdate) => {
        render({ isUpdate, realSelectRagStep: true });

        expect(openSelectRag()).toBe(1);
        // The Embedder's form control writes its value asynchronously.
        await vi.runAllTimersAsync();
        fixture.detectChanges();

        const embedder = host().querySelector('[data-test="create-collection-embedder-select"] button')!;
        const shownNames = Array.from(embedder.querySelectorAll('.model-name, .custom-name'), (name) =>
            name.textContent!.trim()
        );
        expect(shownNames).toEqual(['text-embedding-3-large', 'Large embedder']);
    });
});

describe('CreateCollectionDialogComponent a file still uploading on the upload step', () => {
    afterEach(() => TestBed.inject(HttpTestingController).verify());

    /** Starts uploading "a.pdf" into a collection the way the upload step does; returns the pending request. */
    function startUpload(collectionId: number) {
        const placeholder: DisplayedListDocument = {
            ...VALID_DOCUMENT,
            document_id: undefined,
            source_collection: collectionId,
        };
        TestBed.inject(DocumentsStorageService)
            .uploadDocuments(collectionId, [new File(['x'], 'a.pdf')], [placeholder])
            .subscribe();
        fixture.detectChanges();
        return TestBed.inject(HttpTestingController).expectOne({
            method: 'POST',
            url: `/api/documents/source-collection/${collectionId}/upload/`,
        });
    }

    it('keeps Next disabled until the upload into this collection ends', () => {
        render();
        clickButton('Add file');

        const upload = startUpload(COLLECTION.collection_id);

        expect(buttonLabelled('Next').disabled).toBe(true);

        upload.flush({
            message: 'ok',
            documents: [{ document_id: 1, file_name: 'a.pdf', file_size: 10, file_type: 'pdf', source_collection: 1 }],
        });
        fixture.detectChanges();
        expect(buttonLabelled('Next').disabled).toBe(false);
    });

    it('does not hold Next back for an upload into another collection', () => {
        render();
        clickButton('Add file');

        const upload = startUpload(2);

        expect(buttonLabelled('Next').disabled).toBe(false);
        upload.flush({ message: 'ok', documents: [] });
    });
});
