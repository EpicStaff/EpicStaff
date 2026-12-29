import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { CdkScrollable } from '@angular/cdk/scrolling';
import { NgComponentOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    EnvironmentInjector,
    inject,
    signal,
    ViewChild,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
    ButtonComponent,
    ConfirmationDialogService,
    DialogShellBeforeClose,
    DialogShellComponent,
    StepConfig,
    StepperComponent,
} from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity, extractFieldErrors, extractServerMessage, isSpendLimitRefusal } from '@shared/utils';
import { EMPTY, filter, Observable, of } from 'rxjs';
import { catchError, finalize, map, switchMap, tap } from 'rxjs/operators';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { CreateKnowledgeTourActions } from '../../../create-knowledge-tour/create-knowledge-tour-actions.service';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from '../../../create-knowledge-tour/create-knowledge-tour-anchors';
import { RAG_TYPE_CONFIG } from '../../constants/constants';
import { isValidListDocument } from '../../helpers/is-valid-list-document.util';
import { RagType } from '../../models/base-rag.model';
import { CreateCollectionStep } from '../../models/collection.model';
import { DisplayedListDocument } from '../../models/document.model';
import { IndexingDocumentInfo, RagConfiguration } from '../../models/rag-configuration';
import { CollectionsStorageService } from '../../services/collections-storage.service';
import { DocumentsStorageService } from '../../services/documents-storage.service';
import { IndexingConfirmationDialogService } from '../../services/indexing-confirmation-dialog.service';
import { RagDeleteRegistryService } from '../../services/rag-delete-registry.service';
import { GraphRagTab, GraphRagTabbedViewComponent } from '../graph-rag-tabbed-view/graph-rag-tabbed-view.component';
import { StepSelectRagComponent } from './components/steps/step-select-rag/step-select-rag.component';
import { StepUploadFilesComponent } from './components/steps/step-upload-files/step-upload-files.component';
import { RagCreationStrategy } from './factory/interfaces/rag-creation-strategy.interface';
import { RagStrategyFactory } from './factory/rag-creation.factory';

export interface CreateCollectionDialogData {
    collection_id: number;
    isUpdate?: boolean;
    initialDocumentId?: number;
}

@Component({
    selector: 'app-create-collection-dialog',
    templateUrl: './create-collection-dialog.component.html',
    styleUrls: ['./create-collection-dialog.component.scss'],
    imports: [
        ButtonComponent,
        StepperComponent,
        StepUploadFilesComponent,
        StepSelectRagComponent,
        CdkScrollable,
        DialogShellComponent,
        NgComponentOutlet,
        GraphRagTabbedViewComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CreateCollectionDialogComponent {
    data: CreateCollectionDialogData = inject(DIALOG_DATA);

    private destroyRef = inject(DestroyRef);
    private dialogRef = inject(DialogRef);
    private factory = inject(RagStrategyFactory);
    private collectionsStorageService = inject(CollectionsStorageService);
    private documentsStorageService = inject(DocumentsStorageService);
    private toastService = inject(ToastService);
    private confirmation = inject(ConfirmationDialogService);
    private indexingConfirmation = inject(IndexingConfirmationDialogService);
    private ragDeleteRegistry = inject(RagDeleteRegistryService);
    private permissionService = inject(PermissionsService);
    private tourActions = inject(CreateKnowledgeTourActions);
    // Root environment injector — indexing kicks off fire-and-forget (see `handleIndexing`) and must
    // outlive this dialog, which the tour closes the moment indexing starts.
    private rootInjector = inject(EnvironmentInjector);

    currentStepIndex = signal(0);
    selectedRagType = signal<RagType | null>(null);
    selectedEmbedder = signal<number | null>(null);
    selectedLLM = signal<number | null>(null);
    selectedDocuments = signal<DisplayedListDocument[]>([]);

    // `RagStrategyFactory.create()` returns the same root-provided singleton on every
    // call (there's one NaiveRagStrategy/GraphRagStrategy instance for the whole app),
    // so re-setting it after replacing a rag is a no-op under default `Object.is`
    // equality — dependents like `configurationInputs` would never see the new rag id.
    // Force every `.set()` to be treated as a change instead.
    private strategy = signal<RagCreationStrategy | null>(null, { equal: () => false });

    collection = computed(
        () => this.collectionsStorageService.fullCollections().find((c) => c.collection_id === this.data.collection_id)!
    );
    /** Creating, replacing and indexing a RAG all edit the collection. */
    private readonly canEditCollection = computed(() =>
        canOnEntity(
            this.collectionsStorageService.findCollection(this.data.collection_id) ?? {},
            ActionCode.Update,
            this.permissionService,
            ResourceCode.KnowledgeSources
        )
    );

    isIndexing = computed(() => this.strategy()?.isIndexing() ?? false);

    /** A RAG created while files are still uploading would start without them, so the upload step waits for them. */
    hasUploadsInProgress = computed(() =>
        this.documentsStorageService
            .uploadingDocuments()
            .some((document) => document.source_collection === this.data.collection_id)
    );

    protected isTourLockingHeaderNext = this.tourActions.isHeaderNextLockedByTour;
    protected isTourLockingHeaderBack = this.tourActions.isHeaderBackLockedByTour;

    /** Releases the strategy once the user agrees to drop the edit. */
    readonly confirmClose: DialogShellBeforeClose = () =>
        this.confirmLeavingUpload().pipe(
            tap((canClose) => {
                if (canClose) this.strategy()?.dispose?.();
            })
        );

    constructor() {
        const pickedFileCount = computed(() => this.selectedDocuments().length);
        const invalidPickedFileCount = computed(
            () => this.selectedDocuments().filter((d) => !isValidListDocument(d)).length
        );
        const removeInvalidPickedFiles = () => {
            this.selectedDocuments.update((docs) => docs.filter(isValidListDocument));
        };
        const unregisterDialog = this.tourActions.registerCreateCollectionDialog(() => this.dialogRef.close());
        const unregisterCount = this.tourActions.registerPickedFileCount(pickedFileCount);
        const unregisterInvalid = this.tourActions.registerInvalidPickedFiles(
            invalidPickedFileCount,
            removeInvalidPickedFiles
        );

        const unregisterRag = this.tourActions.registerSelectedRag(this.selectedRagType);
        const unregisterEmbedder = this.tourActions.registerSelectedEmbedder(this.selectedEmbedder);
        this.destroyRef.onDestroy(() => {
            unregisterDialog();
            unregisterCount();
            unregisterInvalid();
            unregisterRag();
            unregisterEmbedder();
        });
    }

    canProceedSelectRag = computed(() => {
        const type = this.selectedRagType();
        if (!type || !this.selectedEmbedder()) return false;
        if (type === 'naive') return true;
        return !!this.selectedLLM();
    });

    steps = computed<StepConfig[]>(() => [
        {
            id: CreateCollectionStep.UPLOAD_FILES,
            label: 'Upload files',
            proceedLabel: 'Next',
            onProceed: () => this.confirmLeavingUpload(),
            canProceed: () =>
                !this.hasUploadsInProgress() &&
                this.selectedDocuments().length > 0 &&
                this.selectedDocuments().every(isValidListDocument),
            hideProceed: () => false,
        },
        {
            id: CreateCollectionStep.SELECT_RAG,
            label: 'Select RAG',
            proceedLabel: 'Next',
            onProceed: () => this.handleCreateRag(),
            canProceed: () => this.canProceedSelectRag(),
            hideProceed: () => false,
        },
        {
            id: CreateCollectionStep.CONFIGURE,
            label: 'Configure',
            proceedLabel: 'Index selected',
            onProceed: () => this.handleIndexing(),
            canProceed: () => this.strategy()?.canIndex() ?? false,
            hideProceed: () => !this.canEditCollection(),
        },
    ]);

    currentStep = computed(() => this.steps()[this.currentStepIndex()]);
    nextHidden = computed(() => this.currentStep().hideProceed());
    isProceeding = signal(false);
    nextDisabled = computed(() => this.isProceeding() || !this.currentStep().canProceed());
    nextText = computed(() => this.currentStep().proceedLabel);
    stepLabels = computed(() => this.steps().map((s) => s.label));

    configurationComponent = computed(() => this.strategy()?.getConfigurationComponent() ?? null);

    configurationInputs = computed(() => this.strategy()?.getConfigurationInputs());

    graphRagId = computed(() => this.strategy()?.getRagId() ?? null);

    showGraphTabs = computed(
        () => this.currentStepIndex() === 2 && this.selectedRagType() === 'graph' && this.graphRagId() != null
    );
    activeTab = computed<GraphRagTab>(() => this.tabbedView()?.activeTab() ?? 'configuration');

    private tabbedView = viewChild(GraphRagTabbedViewComponent);
    private uploadStep = viewChild(StepUploadFilesComponent);

    @ViewChild(NgComponentOutlet, { static: false })
    private strategyComponent!: NgComponentOutlet;

    prevStep() {
        this.currentStepIndex.update((i) => Math.max(i - 1, 0));
    }

    nextStep() {
        if (this.isProceeding() || !this.currentStep().canProceed()) return;

        this.isProceeding.set(true);
        this.currentStep()
            .onProceed()
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isProceeding.set(false))
            )
            .subscribe((success) => {
                if (!success) return;

                const last = this.steps().length - 1;

                this.currentStepIndex.update((i) => {
                    if (i >= last) {
                        return i;
                    }
                    return i + 1;
                });
            });
    }

    private handleCreateRag(): Observable<boolean> {
        const type = this.selectedRagType();
        const embedderId = this.selectedEmbedder();
        const collectionId = this.data.collection_id;
        if (!type || !embedderId) return of(false);

        const existingRag = this.collection().rag_configurations.find((r) => r.rag_type === type);

        const createRag$ = () => {
            const strategy = this.factory.create(type);
            this.strategy.set(strategy);
            return strategy.create(collectionId, embedderId, this.selectedLLM() ?? undefined).pipe(
                switchMap((created) => (created ? this.refreshCollection(collectionId) : of(created))),
                catchError(() => {
                    this.toastService.error('Failed to create RAG');
                    return of(false);
                })
            );
        };

        // delete old rag before creating new
        if (existingRag) {
            const ragName = RAG_TYPE_CONFIG[type].name;
            if (!this.canEditCollection()) {
                return this.confirmation
                    .confirm({
                        title: `Cannot replace ${ragName}`,
                        message:
                            `Creating a new <strong>${ragName}</strong> requires permanently ` +
                            `deleting the existing one first, which needs the <strong>Edit</strong> ` +
                            `permission on this collection. Ask an organization admin to grant it.`,
                        type: 'warning',
                        cancelText: 'Close',
                        hideConfirm: true,
                    })
                    .pipe(map(() => false));
            }

            return this.confirmation
                .confirm({
                    title: `Replace ${ragName}`,
                    message: `Existing <strong>${ragName}</strong> and its indexed documents will be permanently deleted before creating a new one.`,
                    type: 'warning',
                    cancelText: 'Cancel',
                    confirmText: 'Replace',
                })
                .pipe(
                    filter((result) => result === true),
                    switchMap(() => this.ragDeleteRegistry.deleteRag(type, existingRag.rag_id)),
                    switchMap(() => createRag$()),
                    catchError(() => {
                        this.toastService.error('Failed to replace RAG');
                        return of(false);
                    })
                );
        }

        return createRag$();
    }

    private handleIndexing(): Observable<boolean> {
        const strategy = this.strategy();
        const ragType = this.selectedRagType();
        if (!strategy || !ragType || !this.strategyComponent) return of(false);

        const componentInstance: RagConfiguration = this.strategyComponent['_componentRef'].instance;
        const componentData = componentInstance.getConfigurationData();
        const shouldSave = componentInstance.shouldSaveConfig?.() ?? false;
        const pendingDeleteIds = componentInstance.getPendingDeleteDocumentIds?.() ?? [];

        if (!componentData) {
            return of(false);
        }

        const realIndexingDocs = componentInstance.getIndexingDocuments();
        const configIds = realIndexingDocs.map((d) => d.configId);
        const indexingDocs: IndexingDocumentInfo[] = realIndexingDocs.length
            ? realIndexingDocs
            : this.selectedDocuments().map((d) => ({
                  configId: d.document_id!,
                  fileName: d.file_name,
                  wasIndexed: false,
              }));

        const savePending$: Observable<unknown> = componentInstance.uploadPendingForChecked?.() ?? of(null);

        const ragId = strategy.getRagId();
        const modelNames =
            ragId !== null
                ? this.collectionsStorageService.getRagModelNames(this.data.collection_id, ragId, ragType)
                : { embedderName: null, llmName: null };
        const confirmation$ = this.indexingConfirmation.confirm({
            documents: indexingDocs,
            ragType,
            ...modelNames,
            estimate$: strategy.estimateIndexing?.(configIds),
        });

        return confirmation$.pipe(
            takeUntilDestroyed(this.destroyRef),
            filter((result) => result === true),
            switchMap(() => savePending$),
            switchMap(() => {
                if (componentInstance.hasFailedSavesForChecked?.()) {
                    this.toastService.error('Some documents failed to save. Fix the errors and retry.');
                    return EMPTY;
                }
                // Fire-and-forget: the guided tour closes this dialog the moment indexing starts, so we return
                // `true` immediately and let indexing finish in the background. The subscription is tied to the
                // root `DestroyRef` (not the dialog's) so it survives dialog teardown; `ToastService` is also
                // root-scoped, so error toasts from a backend failure still surface after close.
                const rootDestroyRef = this.rootInjector.get(DestroyRef);
                strategy
                    .startIndexing({ ...componentData, configIds, shouldSave, pendingDeleteIds })
                    .pipe(
                        takeUntilDestroyed(rootDestroyRef),
                        catchError((err: HttpErrorResponse) => {
                            const fieldErrors = extractFieldErrors(err);
                            const isShownInline =
                                fieldErrors.length > 0 && !!componentInstance.showsServerErrorsInline?.(fieldErrors);
                            if (isShownInline) {
                                componentInstance.setServerValidationErrors?.(fieldErrors);
                                return of(false);
                            }
                            this.toastService.error(
                                extractServerMessage(err) ?? 'Indexing failed',
                                undefined,
                                undefined,
                                {
                                    fullText: isSpendLimitRefusal(err),
                                }
                            );
                            return of(false);
                        })
                    )
                    .subscribe();
                return of(true);
            })
        );
    }

    /**
     * Loads the collection again so the cache holds the RAG just created: the indexing confirmation takes its embedder
     * and LLM names from there, and otherwise only the next poll (every few seconds) would bring it. A failed load
     * only drops the names from the confirmation, so it never fails the step.
     */
    private refreshCollection(collectionId: number): Observable<boolean> {
        return this.collectionsStorageService.getFullCollection(collectionId, true).pipe(
            map(() => true),
            catchError(() => of(true))
        );
    }

    stopIndexing() {
        const strategy = this.strategy();
        if (!strategy || !this.strategyComponent) return of(false);

        return this.confirmation
            .confirm({
                title: 'Stop indexing',
                message: `Do you want to stop indexing?`,
                type: 'warning',
                cancelText: 'Cancel',
                confirmText: 'Stop indexing',
            })
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                filter((result) => result === true),
                switchMap(() =>
                    strategy.stopIndexing().pipe(
                        catchError(() => {
                            this.toastService.error('Indexing stop failed');
                            return of(false);
                        })
                    )
                )
            )
            .subscribe();
    }

    /** An unsaved document edit on the upload step is dropped only when the user agrees. */
    private confirmLeavingUpload(): Observable<boolean> {
        return this.uploadStep()?.confirmLeave() ?? of(true);
    }

    protected readonly CreateCollectionStep = CreateCollectionStep;
    protected readonly CREATE_KNOWLEDGE_TOUR_ANCHORS = CREATE_KNOWLEDGE_TOUR_ANCHORS;
}
