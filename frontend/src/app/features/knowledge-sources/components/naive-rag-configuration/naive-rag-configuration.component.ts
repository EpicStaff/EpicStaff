import { Dialog } from '@angular/cdk/dialog';
import { CdkScrollable } from '@angular/cdk/scrolling';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    inject,
    input,
    OnInit,
    signal,
    ViewChild,
    WritableSignal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ButtonComponent,
    ConfirmationDialogService,
    largeDialogShellConfig,
    SearchComponent,
    SelectComponent,
    SelectItem,
} from '@shared/components';
import { HasEntityActionDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { extractApiErrors } from '@shared/utils';
import { EMPTY, Observable, of } from 'rxjs';
import { catchError, defaultIfEmpty, switchMap } from 'rxjs/operators';

import { ToastService } from '../../../../services/notifications';
import { CreateKnowledgeTourActions } from '../../../create-knowledge-tour/create-knowledge-tour-actions.service';
import {
    BulkUpdateNaiveRagDocumentsResponse,
    EstimateDocumentConfig,
    UpdateNaiveRagDocumentDtoRequest,
} from '../../models/naive-rag-document.model';
import { IndexingDocumentInfo, RagConfiguration } from '../../models/rag-configuration';
import { ChunkDeepLinkService } from '../../services/chunk-deep-link.service';
import { CollectionsStorageService } from '../../services/collections-storage.service';
import { KnowledgeSourcesPollingService } from '../../services/knowledge-sources-polling.service';
import { NaiveRagService } from '../../services/naive-rag.service';
import { NaiveRagDocumentsStorageService } from '../../services/naive-rag-documents-storage.service';
import { DocumentChunksSectionComponent } from '../document-chunks-section/document-chunks-section.component';
import { EditFileParametersDialogComponent } from '../edit-file-parameters-dialog/edit-file-parameters-dialog.component';
import { ConfigurationTableComponent } from './configuration-table/configuration-table.component';
import { DocumentStatusFilter } from './configuration-table/configuration-table.interface';

@Component({
    selector: 'app-naive-rag-configuration',
    templateUrl: './naive-rag-configuration.component.html',
    styleUrls: ['./naive-rag-configuration.component.scss'],
    imports: [
        CdkScrollable,
        FormsModule,
        SearchComponent,
        ConfigurationTableComponent,
        ButtonComponent,
        DocumentChunksSectionComponent,
        AppSvgIconComponent,
        SelectComponent,
        HasEntityActionDirective,
        MatTooltip,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NaiveRagConfigurationComponent implements OnInit, RagConfiguration {
    private confirmationDialogService = inject(ConfirmationDialogService);
    private naiveRagService = inject(NaiveRagService);
    private destroyRef = inject(DestroyRef);
    private toastService = inject(ToastService);
    private documentsStorageService = inject(NaiveRagDocumentsStorageService);
    private deepLinkService = inject(ChunkDeepLinkService);
    private pollingService = inject(KnowledgeSourcesPollingService);
    private dialog = inject(Dialog);
    private readonly collectionsStorage = inject(CollectionsStorageService);
    private tourActions = inject(CreateKnowledgeTourActions);

    protected readonly isTourMode = signal(false);

    @ViewChild(ConfigurationTableComponent) private table?: ConfigurationTableComponent;

    naiveRagId = input.required<number>();
    collectionId = input.required<number>();
    /** The loaded collection: changing its files' settings and indexing edit it, so they need Edit on it. */
    protected readonly collection = computed(() => this.collectionsStorage.findCollection(this.collectionId()) ?? {});
    canIndexChange = input<WritableSignal<boolean>>();

    statusFilterItems: SelectItem<DocumentStatusFilter>[] = [
        { name: 'Show All', value: 'all' },
        { name: 'Issues', value: 'issues' },
        { name: 'Not indexed', value: 'not_indexed' },
        { name: 'Indexed', value: 'indexed' },
    ];

    searchTerm = signal<string>('');
    statusFilter = signal<DocumentStatusFilter>('all');
    bulkBtnActive = signal<boolean>(false);
    selectedRagDocId = signal<number | null>(null);
    filteredAndCheckedDocIds = signal<number[]>([]);
    tuneChunkOpened = signal<boolean>(false);

    showBulkRow = computed(() => this.bulkBtnActive() && !!this.filteredAndCheckedDocIds().length);

    constructor() {
        effect(() => {
            this.canIndexChange()?.set(this.filteredAndCheckedDocIds().length > 0);
        });
        effect(() => this.setTourMode(this.tourActions.isConfigureStepTourModeActive()));
    }

    private setTourMode(active: boolean): void {
        if (this.isTourMode() === active) return;
        this.isTourMode.set(active);
        if (active) {
            // `toggleAll(allChecked)` writes `checked: !allChecked` — the name describes the pre-click state,
            // not the target state. Passing `false` therefore CHECKS every document, which is what tour mode
            // needs: the user sees every file selected without having to click.
            this.documentsStorageService.toggleAll(false);
        }
    }

    ngOnInit() {
        const id = this.naiveRagId();
        this.documentsStorageService.clear();
        this.documentsStorageService
            .fetchDocumentConfigs(id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => {
                    this.handleDeepLink();
                    if (this.isTourMode()) {
                        this.documentsStorageService.toggleAll(false);
                    }
                },
                error: (e) => {
                    this.toastService.error('Failed to fetch documents');
                    console.error(e);
                },
            });

        this.pollingService.startDocumentConfigsPolling(id, this.collectionId());
        this.destroyRef.onDestroy(() => this.pollingService.stopDocumentConfigsPolling());
    }

    initDocuments() {
        const id = this.naiveRagId();

        this.documentsStorageService.clearPendingDeletes();

        this.naiveRagService
            .initializeDocuments(id)
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                switchMap((response) => {
                    if (response && response.configs_created > 0) {
                        return this.documentsStorageService.fetchDocumentConfigs(id);
                    } else {
                        return EMPTY;
                    }
                })
            )
            .subscribe({
                next: () => {},
                error: (e) => {
                    this.toastService.error('Failed to fetch documents');
                    console.error('Failed to fetch documents:', e);
                },
            });
    }

    /**
     * Bulk-row apply to pending only. Save happens via Index selected.
     */
    applyPendingBulkEdit(patch: UpdateNaiveRagDocumentDtoRequest) {
        const config_ids = this.filteredAndCheckedDocIds();
        if (!config_ids.length) return;

        for (const id of config_ids) {
            this.documentsStorageService.setPendingFields(id, patch);
        }
    }

    applyBulkDelete() {
        const config_ids = this.filteredAndCheckedDocIds();
        if (!config_ids.length) return;

        this.confirmationDialogService
            .confirm({
                title: 'Confirm Deletion',
                message: `Are you sure you want to delete selected file(s)? <br> You can return them by clicking the 'Re-include Files' button.`,
                confirmText: 'Delete',
                cancelText: 'Cancel',
                type: 'info',
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result !== true) return;
                for (const id of config_ids) {
                    this.documentsStorageService.markPendingDelete(id);
                }
            });
    }

    openTuneChunkModal({ ragDocumentId, allDocumentIds }: { ragDocumentId: number; allDocumentIds: number[] }) {
        this.tuneChunkOpened.set(true);
        const dialogRef = this.dialog.open<number>(
            EditFileParametersDialogComponent,
            largeDialogShellConfig({
                data: {
                    ragId: this.naiveRagId(),
                    collectionId: this.collectionId(),
                    ragDocumentId,
                    allDocumentIds,
                },
                restoreFocus: false,
            })
        );

        dialogRef.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((lastEditedDocumentId) => {
            this.tuneChunkOpened.set(false);
            if (lastEditedDocumentId === undefined) return;
            requestAnimationFrame(() => this.table?.focusTuneButton(lastEditedDocumentId));
        });
    }

    getConfigurationData(): unknown {
        return true;
    }

    hasUnsavedChanges(): boolean {
        return (
            this.documentsStorageService.pending().size > 0 || this.documentsStorageService.pendingDeleteIds().size > 0
        );
    }

    bulkDeletePending(): Observable<unknown> {
        return this.documentsStorageService.bulkDeletePending(this.naiveRagId());
    }

    getPendingDeleteDocumentIds(): number[] {
        return Array.from(this.documentsStorageService.pendingDeleteIds());
    }

    getIndexingDocuments(): IndexingDocumentInfo[] {
        const checkedIds = new Set(this.filteredAndCheckedDocIds());
        return this.documentsStorageService
            .documents()
            .filter((d) => checkedIds.has(d.naive_rag_document_id))
            .map((d) => ({
                configId: d.naive_rag_document_id,
                fileName: d.file_name,
                wasIndexed: d.status === 'completed' || d.status === 'outdated',
            }));
    }

    uploadPendingForChecked(): Observable<BulkUpdateNaiveRagDocumentsResponse | null> {
        const id = this.naiveRagId();
        const checkedIds = this.filteredAndCheckedDocIds();
        if (!checkedIds.length) return of(null);

        return this.documentsStorageService.bulkPartialUpdate(id, checkedIds).pipe(
            defaultIfEmpty(null),
            catchError((err: HttpErrorResponse) => {
                const fieldError = extractApiErrors(err).find(({ attr }) => attr !== null);
                this.toastService.error(fieldError?.detail ? `Save failed: ${fieldError.detail}` : 'Save failed');
                return of(null);
            })
        );
    }

    getPendingEstimateConfigsForChecked(): EstimateDocumentConfig[] {
        return this.documentsStorageService.buildPendingEstimateConfigs(this.filteredAndCheckedDocIds());
    }

    hasFailedSavesForChecked(): boolean {
        const checkedIds = new Set(this.filteredAndCheckedDocIds());
        return this.documentsStorageService.documents().some((d) => {
            if (!checkedIds.has(d.naive_rag_document_id)) return false;
            return !!d.errors && Object.keys(d.errors).length > 0;
        });
    }

    private handleDeepLink(): void {
        const params = this.deepLinkService.pending();
        if (!params || params.ragId !== this.naiveRagId()) return;

        const documents = this.documentsStorageService.documents();
        const doc = documents.find((d) => d.naive_rag_document_id === params.documentId);

        if (!doc) {
            this.toastService.error('Deep link: document not found');
            this.deepLinkService.consume();
            this.deepLinkService.clearUrl();
            return;
        }

        this.selectedRagDocId.set(params.documentId);
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
