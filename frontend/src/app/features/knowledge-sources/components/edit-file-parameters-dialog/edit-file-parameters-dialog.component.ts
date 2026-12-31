import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { CdkScrollable } from '@angular/cdk/scrolling';
import {
    AfterViewInit,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    inject,
    signal,
    untracked,
    ViewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, DialogShellBeforeClose, DialogShellComponent } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity } from '@shared/utils';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { UpdateNaiveRagDocumentDtoRequest } from '../../models/naive-rag-document.model';
import { CollectionsStorageService } from '../../services/collections-storage.service';
import { NaiveRagDocumentsStorageService } from '../../services/naive-rag-documents-storage.service';
import { DocumentChunksSectionComponent } from '../document-chunks-section/document-chunks-section.component';
import { TableDocument } from '../naive-rag-configuration/configuration-table/configuration-table.interface';
import { DocumentConfigComponent } from './document-config/document-config.component';

@Component({
    selector: 'app-edit-file-parameters-dialog',
    templateUrl: './edit-file-parameters-dialog.component.html',
    styleUrls: ['./edit-file-parameters-dialog.component.scss'],
    imports: [
        AppSvgIconComponent,
        CdkScrollable,
        DialogShellComponent,
        DocumentConfigComponent,
        DocumentChunksSectionComponent,
        ButtonComponent,
        MatTooltipModule,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class EditFileParametersDialogComponent implements AfterViewInit {
    private dialogRef = inject<DialogRef<number>>(DialogRef);
    private destroyRef = inject(DestroyRef);
    private documentsStorageService = inject(NaiveRagDocumentsStorageService);
    private permissionService = inject(PermissionsService);
    private readonly collectionsStorage = inject(CollectionsStorageService);
    private toast = inject(ToastService);
    readonly data: { ragId: number; collectionId: number; ragDocumentId: number; allDocumentIds: number[] } =
        inject(DIALOG_DATA);

    @ViewChild('chunksSection', { static: true }) chunksSection!: DocumentChunksSectionComponent;
    @ViewChild('formSection', { static: true }) formSection!: DocumentConfigComponent;

    documents = this.documentsStorageService.documents;
    selectedDocumentId = signal<number>(this.data.ragDocumentId);

    // `formSection`/`chunksSection` are static view queries, so the template can't
    // be wrapped in an @if to hide it once the document disappears (e.g. deleted
    // elsewhere while this dialog is open, or a failed delete's poll catches up).
    // Keep rendering the last-known document instead of crashing — the effect
    // below closes the dialog as soon as that happens.
    private lastKnownDocument: TableDocument | null = null;
    document = computed<TableDocument>(() => {
        const found = this.documents().find((d) => d.naive_rag_document_id === this.selectedDocumentId());
        if (found) this.lastKnownDocument = found;
        return found ?? this.lastKnownDocument!;
    });
    currentIndex = computed(() => this.data.allDocumentIds.indexOf(this.selectedDocumentId()));
    isPrevDisabled = computed(() => this.currentIndex() <= 0);
    isNextDisabled = computed(
        () => this.currentIndex() === -1 || this.currentIndex() >= this.data.allDocumentIds.length - 1
    );
    /** The loaded collection of the document: changing its settings and chunking it edit the collection. */
    protected readonly collection = computed(
        () => this.collectionsStorage.findCollection(this.data.collectionId) ?? {}
    );
    canRunChunking = computed<boolean>(() =>
        canOnEntity(this.collection(), ActionCode.Update, this.permissionService, ResourceCode.KnowledgeSources)
    );

    /** ✕, Esc and the backdrop keep the open file's edits as pending, then close with that file's id. */
    readonly keepUnsavedParameters: DialogShellBeforeClose = () => {
        this.captureFormAsPending(this.selectedDocumentId());
        return true;
    };

    constructor() {
        effect(() => {
            const id = this.selectedDocumentId();
            const stillExists = this.documents().some((d) => d.naive_rag_document_id === id);
            if (!stillExists && this.lastKnownDocument) {
                untracked(() => {
                    this.toast.error('This document is no longer available.');
                    this.dialogRef.close();
                });
            }
        });
    }

    ngAfterViewInit(): void {
        this.formSection.form.valueChanges
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.captureFormAsPending(this.selectedDocumentId()));
    }

    nextDocument() {
        const index = this.currentIndex();
        if (index === -1 || index >= this.data.allDocumentIds.length - 1) return;

        this.captureFormAsPending(this.selectedDocumentId());
        this.selectedDocumentId.set(this.data.allDocumentIds[index + 1]);
    }

    prevDocument() {
        const index = this.currentIndex();
        if (index <= 0) return;

        this.captureFormAsPending(this.selectedDocumentId());
        this.selectedDocumentId.set(this.data.allDocumentIds[index - 1]);
    }

    onShowChunks() {
        const documentId = this.selectedDocumentId();
        if (!this.captureFormAsPending(documentId)) return;
        this.chunksSection.runChunking();
    }

    private captureFormAsPending(documentId: number): boolean {
        const strategy = this.formSection.selectedStrategy();
        const form = this.formSection.form;
        const mainParams = form.get('strategyParams')?.get('mainParams');
        const additionalParams = form.get('strategyParams')?.get('additionalParams');

        if (!mainParams || !additionalParams || !strategy || additionalParams.invalid || mainParams.invalid)
            return false;

        const strategyChanged = strategy !== this.document().chunk_strategy;
        const userEdited = mainParams.dirty || additionalParams.dirty || strategyChanged;
        if (!userEdited) return true;

        const baseline = this.document();
        const baselineAdditional = baseline.additional_params;

        const patch: UpdateNaiveRagDocumentDtoRequest = {
            chunk_strategy: strategy,
            ...mainParams.value,
        };

        if (additionalParams.dirty || strategyChanged) {
            const baselineStrategyBlock = baselineAdditional?.[strategy] ?? {};
            patch.additional_params = {
                ...baselineAdditional,
                [strategy]: {
                    ...baselineStrategyBlock,
                    ...additionalParams.value,
                },
            };
        }

        this.documentsStorageService.setPendingFields(documentId, patch);
        return true;
    }
}
