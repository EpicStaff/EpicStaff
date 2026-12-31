import { NgComponentOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, OnChanges, signal } from '@angular/core';
import { FormGroup, ReactiveFormsModule } from '@angular/forms';
import { HelpTooltipComponent, SelectComponent } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity } from '@shared/utils';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { CHUNK_STRATEGIES_SELECT_ITEMS } from '../../../constants/constants';
import { ADDITIONAL_PARAMS_FORM_COMPONENT_MAP } from '../../../enums/additional-params-form.map';
import { NaiveRagChunkStrategy } from '../../../enums/naive-rag-chunk-strategy';
import { TableDocument } from '../../naive-rag-configuration/configuration-table/configuration-table.interface';

@Component({
    selector: 'app-document-config',
    templateUrl: './document-config.component.html',
    styleUrls: ['./document-config.component.scss'],
    imports: [SelectComponent, ReactiveFormsModule, NgComponentOutlet, HelpTooltipComponent],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DocumentConfigComponent implements OnChanges {
    private permissionService = inject(PermissionsService);

    document = input.required<TableDocument>();
    ragId = input.required<number>();
    /** The collection of the document: changing its settings edits it. */
    collection = input.required<{ readonly entity_actions_allowed?: readonly ActionCode[] }>();

    canUpdateKnowledges = computed<boolean>(() =>
        canOnEntity(this.collection(), ActionCode.Update, this.permissionService, ResourceCode.KnowledgeSources)
    );

    selectedStrategy = signal<NaiveRagChunkStrategy | null>(null);

    // Snapshot of the document at the moment the selected document ID changed.
    // Polling updates the underlying signal every 5s with a fresh object reference,
    // which would otherwise reset the form. We only re-snapshot when the doc ID changes.
    private snapshotDoc = signal<TableDocument | null>(null);
    private lastDocId: number | null = null;

    onSelectedStrategyChange(value: unknown): void {
        if (value == null) {
            this.selectedStrategy.set(null);
            return;
        }
        const strategies = Object.values(NaiveRagChunkStrategy) as string[];
        if (typeof value === 'string' && strategies.includes(value)) {
            this.selectedStrategy.set(value as NaiveRagChunkStrategy);
        }
    }

    private additionalFormParams = computed(() => {
        const document = this.snapshotDoc();
        if (!document) return;
        const additionalParams = document.additional_params;

        switch (this.selectedStrategy()) {
            case 'markdown':
                return {
                    chunk_size: document.chunk_size,
                    chunk_overlap: document.chunk_overlap,
                    headers_to_split_on: [],
                    return_each_line: true,
                    strip_headers: false,
                };
            case 'character':
                return {
                    chunk_size: document.chunk_size,
                    chunk_overlap: document.chunk_overlap,
                    regex: additionalParams['character']?.['regex'],
                };
            case 'csv':
                return {
                    rows_in_chunk: additionalParams['csv']?.['rows_in_chunk'],
                    headers_level: additionalParams['csv']?.['headers_level'],
                };
            case 'json':
                return {
                    chunk_size: document.chunk_size,
                    chunk_overlap: document.chunk_overlap,
                };
            case 'html':
                return {
                    chunk_size: document.chunk_size,
                    chunk_overlap: document.chunk_overlap,
                    preserve_links: additionalParams['html']?.['preserve_links'],
                    normalize_text: additionalParams['html']?.['normalize_text'],
                    external_metadata: additionalParams['html']?.['external_metadata'],
                    denylist_tags: additionalParams['html']?.['denylist_tags'],
                };
            case 'token':
                return {
                    chunk_size: document.chunk_size,
                    chunk_overlap: document.chunk_overlap,
                };
            default:
                return;
        }
    });
    formComponent = computed(() => {
        const strategy = this.selectedStrategy();
        if (!strategy) return null;

        return ADDITIONAL_PARAMS_FORM_COMPONENT_MAP[strategy];
    });
    componentInputs = computed(() => ({
        parentForm: this.form,
        params: this.additionalFormParams(),
        canUpdate: this.canUpdateKnowledges(),
    }));

    form: FormGroup = new FormGroup({});

    ngOnChanges() {
        const doc = this.document();
        // Only re-snapshot / reset strategy when the selected document actually changed.
        // Polling reassigns the doc reference every tick but we must not reset the form then.
        if (doc.naive_rag_document_id === this.lastDocId) return;

        this.lastDocId = doc.naive_rag_document_id;
        this.snapshotDoc.set(doc);
        this.selectedStrategy.set(doc.chunk_strategy);
    }

    protected readonly chunkStrategySelectItems = CHUNK_STRATEGIES_SELECT_ITEMS;
}
