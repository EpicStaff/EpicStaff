import { DIALOG_DATA } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, Signal, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ConfirmationDialogService, ConfirmationResult, DialogShellBeforeClose } from '@shared/components';
import { Observable, of } from 'rxjs';
import { filter, map, switchMap } from 'rxjs/operators';

import { ToastService } from '../../../../services/notifications';
import { RagType } from '../../models/base-rag.model';
import { EstimateDocumentConfig } from '../../models/naive-rag-document.model';
import { IndexingDocumentInfo } from '../../models/rag-configuration';
import { CollectionsStorageService } from '../../services/collections-storage.service';
import { IndexingConfirmationDialogService } from '../../services/indexing-confirmation-dialog.service';
import { KnowledgeSourcesPollingService } from '../../services/knowledge-sources-polling.service';
import { RagIndexingService } from '../../services/rag-indexing.service';
import { IndexingConfirmationDialogData } from '../indexing-confirmation-dialog/indexing-confirmation-dialog.component';

@Component({
    changeDetection: ChangeDetectionStrategy.Eager,
    template: '',
})
export abstract class RagConfigurationDialogComponent {
    protected data: { ragId: number; ragType: RagType; collectionId: number } = inject(DIALOG_DATA);
    protected destroyRef = inject(DestroyRef);
    protected toast = inject(ToastService);
    protected confirmation = inject(ConfirmationDialogService);
    protected ragIndexingService = inject(RagIndexingService);
    protected pollingService = inject(KnowledgeSourcesPollingService);
    protected collectionsStorage = inject(CollectionsStorageService);
    private indexingConfirmation = inject(IndexingConfirmationDialogService);

    /** The loaded collection of the RAG: indexing edits it, so it needs Edit on it. */
    protected readonly collection = computed(
        () => this.collectionsStorage.findCollection(this.data.collectionId) ?? {}
    );

    protected readonly isPreparingIndexing = signal(false);

    protected readonly estimatesIndexing: boolean = false;

    /** Names the configuration in the unsaved-changes question, for example "Naive RAG". */
    protected abstract readonly ragLabel: string;
    protected abstract readonly hasUnsavedChanges: Signal<boolean>;

    readonly confirmClose: DialogShellBeforeClose = () => {
        if (!this.hasUnsavedChanges()) return true;

        return this.confirmation
            .confirm({
                title: 'Unsaved Changes',
                message: `You have unsaved changes in your ${this.ragLabel} Configuration. Would you like to leave?`,
                type: 'warning',
                cancelText: 'Cancel',
                confirmText: 'Leave',
            })
            .pipe(map((result) => result === true));
    };

    protected abstract runIndexing(): void;

    stopIndexing(documentConfigIds?: number[]) {
        this.confirmation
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
                    this.ragIndexingService.stopIndexing({
                        rag_id: this.data.ragId,
                        rag_type: this.data.ragType,
                    })
                )
            )
            .subscribe({
                next: () => {
                    this.toast.success('Indexing stop requested');
                    this.pollingService.discardTrackedProcessingIds(documentConfigIds ?? []);
                },
                error: () => this.toast.error('Indexing stop failed'),
            });
    }

    protected confirmIndexing(
        documents: IndexingDocumentInfo[],
        configIds: number[],
        documentConfigs?: EstimateDocumentConfig[]
    ): Observable<ConfirmationResult> {
        const { ragId, ragType, collectionId } = this.data;
        const dialogData: IndexingConfirmationDialogData = {
            documents,
            ragType,
            ...this.collectionsStorage.getRagModelNames(collectionId, ragId, ragType),
        };
        if (!this.estimatesIndexing) return this.indexingConfirmation.confirm(dialogData);

        const estimate$ = configIds.length
            ? this.ragIndexingService.estimateIndexingOrNull(
                  {
                      rag_id: this.data.ragId,
                      rag_type: this.data.ragType,
                      document_config_ids: configIds,
                  },
                  documentConfigs
              )
            : of(null);

        return this.indexingConfirmation.confirm({ ...dialogData, estimate$ });
    }
}
