import { ChangeDetectionStrategy, Component, DestroyRef, inject, input, model, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { HelpTooltipComponent, LlmModelSelectorComponent, SelectComponent, SelectItem } from '@shared/components';
import { EmbeddingConfig } from '@shared/models';
import { EmbeddingConfigsService, LLMConfigService } from '@shared/services';
import { map } from 'rxjs/operators';

import { NewKnowledgeDefaultsService } from '../../../../../../../services/new-knowledge-defaults.service';
import { ToastService } from '../../../../../../../services/notifications';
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

    embeddingConfigs = signal<SelectItem<number>[]>([]);
    llmModels = signal<SelectItem[]>([]);

    selectedRag = model<RagType | null>(null);
    selectedEmbedder = model<number | null>(null);
    selectedLLM = model<number | null>(null);

    private destroyRef = inject(DestroyRef);
    private embeddingConfigService = inject(EmbeddingConfigsService);
    private toastService = inject(ToastService);
    private llmConfigService = inject(LLMConfigService);
    private knowledgeDefaults = inject(NewKnowledgeDefaultsService);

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
                    return configs.map(
                        (embedConfig: EmbeddingConfig): SelectItem<number> => ({
                            name: embedConfig.custom_name,
                            value: embedConfig.id,
                        })
                    );
                })
            )
            .subscribe({
                next: (configs: SelectItem<number>[]) => {
                    this.embeddingConfigs.set(configs);
                    this.preselectMyEmbedder(configs);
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
        if (rag.disabled) return;

        this.selectedRag.set(rag.value);
    }

    /** Picks the user's embedder for the active org while the org still has it, unless one is picked already. */
    private preselectMyEmbedder(configs: SelectItem<number>[]): void {
        if (this.selectedEmbedder() !== null) return;
        const mine = this.knowledgeDefaults.embedderAmong(configs.map((config) => config.value));
        if (mine !== null) this.selectedEmbedder.set(mine);
    }

    protected readonly RAG_TYPES = RAG_TYPES;
}
