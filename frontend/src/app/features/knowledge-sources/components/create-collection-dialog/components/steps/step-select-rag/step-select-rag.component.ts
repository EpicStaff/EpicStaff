import {
    ChangeDetectionStrategy,
    Component,
    DestroyRef,
    effect,
    inject,
    input,
    model,
    OnInit,
    signal,
    untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { HelpTooltipComponent, LlmModelSelectorComponent, SelectComponent, SelectItem } from '@shared/components';
import { EmbeddingConfig } from '@shared/models';
import { DefaultModelsStorageService, EmbeddingConfigsService, LLMConfigService } from '@shared/services';
import { of } from 'rxjs';
import { catchError, map } from 'rxjs/operators';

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
    /**
     * Fills an empty Embedder with the organization's default embedding model configuration. Only the wizard of a new
     * collection asks for it; the "Update RAG in Collection" wizard of an existing one leaves the Embedder empty.
     */
    preselectDefaultEmbedder = input<boolean>(false);

    embeddingConfigs = signal<SelectItem[]>([]);
    llmModels = signal<SelectItem[]>([]);

    selectedRag = model<RagType | null>(null);
    selectedEmbedder = model<number | null>(null);
    selectedLLM = model<number | null>(null);

    /**
     * The default embedding model configuration from this step's own reload: `undefined` until it answers, `null` when
     * there is no default or the load failed. The shared cache is not read, since an earlier page may have filled it
     * with a default that has changed since.
     */
    private readonly defaultEmbedderId = signal<number | null | undefined>(undefined);

    /**
     * Waits for both the embedding configs and the reloaded defaults, whichever arrives last. The Embedder has no empty
     * option, so once it holds a value the user (or an earlier preselect) chose it, and it is left alone. A default that
     * is not in the list (deleted since) is not preselected.
     */
    private readonly preselectDefaultEmbedderEffect = effect(() => {
        if (!this.preselectDefaultEmbedder()) return;
        const defaultEmbedderId = this.defaultEmbedderId();
        if (defaultEmbedderId === undefined || defaultEmbedderId === null) return;
        if (!this.embeddingConfigs().some((item) => item.value === defaultEmbedderId)) return;
        if (untracked(this.selectedEmbedder) !== null) return;
        this.selectedEmbedder.set(defaultEmbedderId);
    });

    private destroyRef = inject(DestroyRef);
    private embeddingConfigService = inject(EmbeddingConfigsService);
    private toastService = inject(ToastService);
    private llmConfigService = inject(LLMConfigService);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);

    ngOnInit() {
        this.getEmbeddingConfigs();
        this.getLLMConfigs();
        // The step is rebuilt each time the user goes back to it; an Embedder already chosen needs no default.
        if (this.preselectDefaultEmbedder() && this.selectedEmbedder() === null) this.loadDefaultModels();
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

    /** A failed load leaves the defaults unknown: the Embedder stays empty, as it is with no default. */
    private loadDefaultModels(): void {
        this.defaultModelsStorage
            .loadDefaultModels(true)
            .pipe(
                map((defaultModels) => defaultModels?.embedding_config ?? null),
                catchError(() => of(null)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((defaultEmbedderId) => this.defaultEmbedderId.set(defaultEmbedderId));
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

    protected readonly RAG_TYPES = RAG_TYPES;
}
