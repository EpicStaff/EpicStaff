import { ChangeDetectionStrategy, Component, DestroyRef, inject, input, model, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { HelpTooltipComponent, LlmModelSelectorComponent, SelectComponent, SelectItem } from '@shared/components';
import { EmbeddingConfig } from '@shared/models';
import { EmbeddingConfigsService, LLMConfigService } from '@shared/services';
import { map } from 'rxjs/operators';

import { ToastService } from '../../../../../../../services/notifications';
import { CreateKnowledgeTourActions } from '../../../../../../create-knowledge-tour/create-knowledge-tour-actions.service';
import { CREATE_KNOWLEDGE_TOUR_ANCHORS } from '../../../../../../create-knowledge-tour/create-knowledge-tour-anchors';
import { RAG_TYPES } from '../../../../../constants/constants';
import { Rag, RagType } from '../../../../../models/base-rag.model';
import { CreateCollectionDtoResponse } from '../../../../../models/collection.model';
import { RagTypeComponent } from './rag-type/rag-type.component';

@Component({
    selector: 'app-step-select-rag',
    templateUrl: './step-select-rag.component.html',
    styleUrls: ['./step-select-rag.component.scss'],
    imports: [RagTypeComponent, SelectComponent, HelpTooltipComponent, LlmModelSelectorComponent, FormsModule],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class StepSelectRagComponent implements OnInit {
    collection = input.required<CreateCollectionDtoResponse>();

    embeddingConfigs = signal<SelectItem[]>([]);
    llmModels = signal<SelectItem[]>([]);

    selectedRag = model<RagType | null>(null);
    selectedEmbedder = model<number | null>(null);
    selectedLLM = model<number | null>(null);

    private destroyRef = inject(DestroyRef);
    private embeddingConfigService = inject(EmbeddingConfigsService);
    private toastService = inject(ToastService);
    private llmConfigService = inject(LLMConfigService);
    private readonly tourActions = inject(CreateKnowledgeTourActions);

    protected readonly isKnowledgeTourLockingNaive = this.tourActions.isNaiveRagCardLockedByTour;

    ngOnInit() {
        this.getEmbeddingConfigs();
        this.getLLMConfigs();
    }

    private getEmbeddingConfigs() {
        this.embeddingConfigService
            .getEmbeddingConfigs()
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                map((configs) => {
                    return configs.map((embedConfig: EmbeddingConfig) => ({
                        name: embedConfig.custom_name,
                        value: embedConfig.id,
                    }));
                })
            )
            .subscribe({
                next: (configs: SelectItem[]) => {
                    this.embeddingConfigs.set(configs);
                },
                error: (error) => {
                    this.toastService.error('Failed to load embedding model configurations.');
                    console.error('Error loading embedding configs:', error);
                },
            });
    }

    private getLLMConfigs() {
        this.llmConfigService
            .getAllConfigsLLM()
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                map((configs) => {
                    return configs.map((config) => ({
                        name: config.custom_name,
                        value: config.id,
                    }));
                })
            )
            .subscribe({
                next: (models: SelectItem[]) => {
                    this.llmModels.set(models);
                },
                error: (error) => {
                    this.toastService.error('Failed to load AI models.');
                    console.error('Error loading LLM Models:', error);
                },
            });
    }

    public onSelectRag(rag: Rag): void {
        if (this.cardDisabled(rag)) return;

        this.selectedRag.set(rag.value);
    }

    protected cardDisabled(rag: Rag): boolean {
        return !!rag.disabled || (this.isKnowledgeTourLockingNaive() && rag.value !== 'naive');
    }

    protected readonly RAG_TYPES = RAG_TYPES;
    protected readonly CREATE_KNOWLEDGE_TOUR_ANCHORS = CREATE_KNOWLEDGE_TOUR_ANCHORS;
}
