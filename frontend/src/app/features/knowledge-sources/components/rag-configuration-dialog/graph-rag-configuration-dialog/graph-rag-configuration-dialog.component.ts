import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, inject, OnInit, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ButtonComponent } from '@shared/components';
import { HasEntityActionDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { extractFieldErrors, extractServerMessage, isSpendLimitRefusal } from '@shared/utils';
import { EMPTY, Observable, of } from 'rxjs';
import { filter, finalize, switchMap, tap } from 'rxjs/operators';

import { CollectionGraphRag } from '../../../models/graph-rag.model';
import { GraphRagService } from '../../../services/graph-rag.service';
import { GraphRagDocumentsStorageService } from '../../../services/graph-rag-documents-storage.service';
import { GraphRagConfigurationComponent } from '../../graph-rag-configuration/graph-rag-configuration.component';
import { GraphRagTabbedViewComponent } from '../../graph-rag-tabbed-view/graph-rag-tabbed-view.component';
import { RagConfigurationDialogComponent } from '../rag-configuration-dialog.component';

@Component({
    selector: 'app-graph-rag-configuration-dialog',
    templateUrl: './graph-rag-configuration-dialog.component.html',
    styleUrls: ['../rag-configuration-dialog.component.scss'],
    imports: [ButtonComponent, GraphRagConfigurationComponent, GraphRagTabbedViewComponent, HasEntityActionDirective],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class GraphRagConfigurationDialog extends RagConfigurationDialogComponent implements OnInit {
    private graphRagService = inject(GraphRagService);
    private graphRagDocumentsStorage = inject(GraphRagDocumentsStorageService);
    private ragConfiguration = viewChild(GraphRagConfigurationComponent);
    private tabbedView = viewChild(GraphRagTabbedViewComponent);

    readonly activeTab = computed(() => this.tabbedView()?.activeTab() ?? 'configuration');

    graphRag = signal<CollectionGraphRag | null>(null);

    docConfigIds = computed(
        () =>
            this.ragConfiguration()
                ?.getIndexingDocuments()
                .map((d) => d.configId) ?? []
    );
    // Distinct from docConfigIds (checked checkboxes, only meaningful for starting a
    // new run): reopening this dialog while indexing is already running mounts a fresh
    // component with nothing checked, so "Stop indexing" needs the actually-processing
    // ids instead — mirrors NaiveRagConfigurationDialog.processingDocIds.
    processingDocIds = computed(() => {
        const processing = this.collectionsStorage.processingConfigIds();
        return this.graphRagDocumentsStorage
            .documents()
            .map((d) => d.graph_rag_document_id)
            .filter((id) => processing.has(id));
    });
    hasUnsavedChanges = computed(() => this.ragConfiguration()?.hasUnsavedChanges() ?? false);
    indexingDisabled = computed(
        () => this.isPreparingIndexing() || (!this.docConfigIds().length && !this.hasUnsavedChanges())
    );
    runButtonLabel = computed(() => {
        return this.ragConfiguration()?.indexMode() === 'total_reindex' ? 'Reindex selected' : 'Index selected';
    });
    isIndexing = computed(() => this.collectionsStorage.getRagStatus(this.data.ragId, 'graph') === 'processing');

    ngOnInit() {
        this.getGraphRag(this.data.ragId);
    }

    getGraphRag(id: number): void {
        this.graphRagService
            .getRagById(id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((graphRag) => this.graphRag.set(graphRag));
    }

    onClose() {
        if (!this.hasUnsavedChanges()) {
            this.dialogRef.close();
            return;
        }

        this.confirmation
            .confirm({
                title: 'Unsaved Changes',
                message: 'You have unsaved changes in your Graph RAG Configuration. Would you like to leave?',
                type: 'warning',
                cancelText: 'Cancel',
                confirmText: 'Leave',
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result === true) this.dialogRef.close();
            });
    }

    runIndexing() {
        if (this.isPreparingIndexing()) return;

        const ragComponent = this.ragConfiguration();
        if (!ragComponent) return;

        const config = ragComponent.getConfigurationData();
        if (!config) return;

        const ragId = this.data.ragId;
        const configIds = this.docConfigIds();
        const shouldSave = ragComponent.shouldSaveConfig();
        const pendingDeleteIds = ragComponent.getPendingDeleteDocumentIds();

        if (!configIds.length && !this.hasUnsavedChanges()) return;

        const delete$: Observable<unknown> = pendingDeleteIds.length ? ragComponent.bulkDeletePending(ragId) : of(null);

        const save$: Observable<unknown> = shouldSave
            ? this.graphRagService
                  .updateRagIndexConfigs(ragId, config)
                  .pipe(
                      tap(() =>
                          this.graphRag.update((prev) =>
                              prev ? { ...prev, index_config: { ...prev.index_config, ...config } } : prev
                          )
                      )
                  )
            : of(null);

        this.isPreparingIndexing.set(true);
        this.confirmIndexing(ragComponent.getIndexingDocuments(), configIds)
            .pipe(
                filter((result) => result === true),
                switchMap(() => delete$),
                switchMap(() => save$),
                switchMap(() => {
                    if (!configIds.length) {
                        this.toast.success('Changes saved');
                        return EMPTY;
                    }
                    return this.ragIndexingService
                        .startIndexing({
                            rag_id: ragId,
                            rag_type: 'graph',
                            document_config_ids: configIds,
                        })
                        .pipe(
                            tap(() => {
                                this.toast.success('Indexing started');
                                this.collectionsStorage.markRagAsProcessing(ragId);
                                this.collectionsStorage.markConfigsAsProcessing(configIds);
                            })
                        );
                }),
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isPreparingIndexing.set(false))
            )
            .subscribe({
                error: (err: HttpErrorResponse) => {
                    const fieldErrors = extractFieldErrors(err);
                    if (fieldErrors.length && ragComponent.showsServerErrorsInline(fieldErrors)) {
                        ragComponent.setServerValidationErrors(fieldErrors);
                        return;
                    }
                    this.toast.error(extractServerMessage(err) ?? 'Files re-indexing failed', undefined, undefined, {
                        fullText: isSpendLimitRefusal(err),
                    });
                },
            });
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
