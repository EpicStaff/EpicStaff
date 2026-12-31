// Pins where the Graph RAG dialog says why indexing was refused (under the fields or in a toast) at the unit layer:
// the configuration component it drives is replaced with a fake that knows which fields it shows.
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, forwardRef, input, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { ApiErrorDetail } from '@shared/models';
import { Observable, of, throwError } from 'rxjs';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../services/notifications';
import {
    createFakeDialogRef,
    FakeDialogRef,
} from '../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CollectionsStorageService } from '../../../services/collections-storage.service';
import { GraphRagService } from '../../../services/graph-rag.service';
import { GraphRagDocumentsStorageService } from '../../../services/graph-rag-documents-storage.service';
import { IndexingConfirmationDialogService } from '../../../services/indexing-confirmation-dialog.service';
import { KnowledgeSourcesPollingService } from '../../../services/knowledge-sources-polling.service';
import { RagIndexingService } from '../../../services/rag-indexing.service';
import { GraphRagConfigurationComponent } from '../../graph-rag-configuration/graph-rag-configuration.component';
import { GraphRagTabbedViewComponent } from '../../graph-rag-tabbed-view/graph-rag-tabbed-view.component';
import { GraphRagConfigurationDialog } from './graph-rag-configuration-dialog.component';

describe('GraphRagConfigurationDialog indexing refused', () => {
    /** A configuration showing the fields `fields`; it records the errors it was asked to show under them. */
    function fakeConfiguration(fields: string[]) {
        const shownInline: ApiErrorDetail[] = [];
        return {
            shownInline,
            getConfigurationData: () => ({}),
            getIndexingDocuments: () => [{ configId: 7, fileName: 'a.pdf', wasIndexed: false }],
            shouldSaveConfig: () => false,
            getPendingDeleteDocumentIds: () => [],
            hasUnsavedChanges: () => false,
            setServerValidationErrors: (errors: ApiErrorDetail[]) => shownInline.push(...errors),
            showsServerErrorsInline: (errors: ApiErrorDetail[]) =>
                errors.every((error) => error.attr !== null && fields.includes(error.attr)),
        };
    }

    function refusal(attr: string, detail: string): HttpErrorResponse {
        return new HttpErrorResponse({
            status: 400,
            error: { type: 'validation_error', errors: [{ code: 'invalid', detail, attr, context: null }] },
        });
    }

    function runIndexing(configuration: ReturnType<typeof fakeConfiguration>, error: HttpErrorResponse) {
        const toastError = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                { provide: DIALOG_DATA, useValue: { ragId: 3, ragType: 'graph', collectionId: 1 } },
                { provide: DialogRef, useValue: createFakeDialogRef() },
                { provide: ToastService, useValue: { error: toastError, success: vi.fn() } },
                { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
                { provide: IndexingConfirmationDialogService, useValue: { confirm: () => of(true) } },
                { provide: RagIndexingService, useValue: { startIndexing: () => throwError(() => error) } },
                { provide: KnowledgeSourcesPollingService, useValue: {} },
                {
                    provide: CollectionsStorageService,
                    useValue: {
                        processingConfigIds: signal(new Set<number>()),
                        getRagStatus: () => 'new',
                        getRagModelNames: () => ({ embedderName: null, llmName: null }),
                    },
                },
                { provide: GraphRagService, useValue: {} },
                { provide: GraphRagDocumentsStorageService, useValue: { documents: signal([]) } },
            ],
        });
        const dialog = TestBed.runInInjectionContext(() => new GraphRagConfigurationDialog());
        Reflect.set(dialog, 'ragConfiguration', () => configuration);

        dialog.runIndexing();

        return { toastError };
    }

    it('says in a toast why indexing was refused when the error names a field the configuration does not show', () => {
        const configuration = fakeConfiguration(['chunk_size']);

        const { toastError } = runIndexing(configuration, refusal('document_ids', 'Unknown document.'));

        expect(toastError).toHaveBeenCalledOnce();
        const [message, , , options] = toastError.mock.calls[0];
        expect(message).toBe('document_ids: Unknown document.');
        expect(options?.fullText ?? false).toBe(false);
        expect(configuration.shownInline).toEqual([]);
    });

    it('shows the error under its field, and no toast, when the configuration shows that field', () => {
        const configuration = fakeConfiguration(['chunk_size']);

        const { toastError } = runIndexing(configuration, refusal('chunk_size', 'Too small.'));

        expect(configuration.shownInline.map((error) => error.detail)).toEqual(['Too small.']);
        expect(toastError).not.toHaveBeenCalled();
    });
});

// jsdom has no ResizeObserver; the overflow tooltips of the shell and its buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

@Component({ selector: 'app-graph-rag-tabbed-view', template: '<ng-content />' })
class GraphRagTabbedViewStubComponent {
    readonly ragId = input.required<number>();
    readonly activeTab = signal('configuration');
}

/** The configuration, reduced to whether it holds edits that are not saved yet. */
@Component({
    selector: 'app-graph-rag-configuration',
    template: '',
    providers: [
        { provide: GraphRagConfigurationComponent, useExisting: forwardRef(() => GraphRagConfigurationStubComponent) },
    ],
})
class GraphRagConfigurationStubComponent {
    readonly graphRag = input.required<unknown>();
    readonly hasUnsavedChanges = signal(false);
    readonly indexMode = signal('update_new');
    getIndexingDocuments(): unknown[] {
        return [];
    }
}

describe('GraphRagConfigurationDialog closing', () => {
    let fixture: ComponentFixture<GraphRagConfigurationDialog>;
    let dialogRef: FakeDialogRef;
    let confirm: ReturnType<typeof vi.fn<() => Observable<ConfirmationResult>>>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = createFakeDialogRef();
        confirm = vi.fn<() => Observable<ConfirmationResult>>();
        TestBed.configureTestingModule({
            imports: [GraphRagConfigurationDialog],
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: { ragId: 3, ragType: 'graph', collectionId: 1 } },
                { provide: ToastService, useValue: { error: vi.fn(), success: vi.fn() } },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: IndexingConfirmationDialogService, useValue: { confirm: vi.fn() } },
                { provide: RagIndexingService, useValue: {} },
                { provide: KnowledgeSourcesPollingService, useValue: {} },
                {
                    provide: CollectionsStorageService,
                    // No loaded collection: its role's permissions decide.
                    useValue: {
                        processingConfigIds: signal(new Set<number>()),
                        getRagStatus: () => 'new',
                        findCollection: () => undefined,
                    },
                },
                { provide: GraphRagService, useValue: { getRagById: () => of({ graph_rag_id: 3 }) } },
                { provide: GraphRagDocumentsStorageService, useValue: { documents: signal([]) } },
                { provide: PermissionsService, useValue: { can: () => true } },
            ],
        });
        TestBed.overrideComponent(GraphRagConfigurationDialog, {
            remove: { imports: [GraphRagConfigurationComponent, GraphRagTabbedViewComponent] },
            add: { imports: [GraphRagConfigurationStubComponent, GraphRagTabbedViewStubComponent] },
        });
        fixture = TestBed.createComponent(GraphRagConfigurationDialog);
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    function editConfiguration(): void {
        fixture.debugElement
            .query((element) => element.name === 'app-graph-rag-configuration')
            .injector.get(GraphRagConfigurationStubComponent)
            .hasUnsavedChanges.set(true);
        fixture.detectChanges();
    }

    const dismissals: [string, () => void][] = [
        [
            'Close',
            () =>
                Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('header button'))
                    .find((button) => button.textContent?.trim() === 'Close')!
                    .click(),
        ],
        [
            'Escape',
            () => dialogRef.keydownEvents.next(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })),
        ],
        ['a backdrop click', () => dialogRef.backdropClick.next(new MouseEvent('click'))],
    ];

    it.each(dismissals)('closes on %s without asking when nothing is unsaved', (_case, dismiss) => {
        dismiss();

        expect(confirm).not.toHaveBeenCalled();
        expect(dialogRef.close).toHaveBeenCalledOnce();
    });

    it.each(dismissals)('asks on %s with unsaved changes and closes only on Leave', (_case, dismiss) => {
        editConfiguration();
        confirm.mockReturnValueOnce(of(false));

        dismiss();
        expect(dialogRef.close).not.toHaveBeenCalled();

        confirm.mockReturnValueOnce(of(true));
        dismiss();

        expect(confirm).toHaveBeenCalledTimes(2);
        expect(dialogRef.close).toHaveBeenCalledOnce();
    });
});
