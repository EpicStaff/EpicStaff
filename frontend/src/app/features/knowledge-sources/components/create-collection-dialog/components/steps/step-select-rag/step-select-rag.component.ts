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
import { HelpTooltipComponent, LlmModelSelectorComponent } from '@shared/components';
import { LlmConfigSelection } from '@shared/models';
import {
    BinnedModelConfigsService,
    DefaultModelsStorageService,
    EmbeddingConfigStorageService,
    LLMConfigService,
} from '@shared/services';
import { of } from 'rxjs';
import { catchError, map } from 'rxjs/operators';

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
    imports: [RagTypeComponent, HelpTooltipComponent, LlmModelSelectorComponent, FormsModule],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class StepSelectRagComponent implements OnInit {
    collection = input.required<CreateCollectionDtoResponse>();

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
     * Ids of the embedding configs in this step's own forced reload: `null` until it answers. The Embedder selector
     * shows the shared list, which an earlier page may have filled before a config was deleted, and which changes again
     * whenever a config is created from the selector or fetched or updated elsewhere. The default is checked against
     * this reload only, so none of those changes re-runs the preselect.
     */
    private readonly reloadedEmbeddingConfigIds = signal<ReadonlySet<number> | null>(null);

    /**
     * Fills an empty Embedder with the organization's default embedding model configuration: both wizards, of a new
     * collection and "Update RAG in Collection", create a new RAG that starts without one.
     * Reads only this step's own two answers, the reloaded config ids and the reloaded defaults, so it fills the
     * Embedder at most once, when the later of them arrives, and only if the Embedder is still empty then. After that
     * the Embedder is the user's: a Clear stays empty. A default that is not in the reloaded list (deleted since) is
     * not preselected.
     */
    private readonly preselectDefaultEmbedderEffect = effect(() => {
        const defaultEmbedderId = this.defaultEmbedderId();
        const reloadedConfigIds = this.reloadedEmbeddingConfigIds();
        if (defaultEmbedderId === undefined || defaultEmbedderId === null) return;
        if (reloadedConfigIds === null || !reloadedConfigIds.has(defaultEmbedderId)) return;
        if (untracked(this.selectedEmbedder) !== null) return;
        this.selectedEmbedder.set(defaultEmbedderId);
    });

    private destroyRef = inject(DestroyRef);
    private toastService = inject(ToastService);
    private readonly embeddingConfigStorage = inject(EmbeddingConfigStorageService);
    private readonly binnedModelConfigs = inject(BinnedModelConfigsService);
    private readonly defaultModelsStorage = inject(DefaultModelsStorageService);
    private llmConfigService = inject(LLMConfigService);
    private readonly tourActions = inject(CreateKnowledgeTourActions);

    protected readonly isKnowledgeTourLockingNaive = this.tourActions.isNaiveRagCardLockedByTour;

    ngOnInit() {
        // Forces fresh lists; the selector reuses these requests or the cache, so no second ones are sent.
        this.reloadEmbeddingConfigs();
        // The step is rebuilt each time the user goes back to it; an Embedder already chosen needs no default.
        if (this.selectedEmbedder() === null) this.loadDefaultModels();
    }

    public onSelectRag(rag: Rag): void {
        if (this.cardDisabled(rag)) return;

        this.selectedRag.set(rag.value);
    }

    /** No "Use Default" option is offered here, so the selection is a config id, or null once cleared. */
    public onSelectEmbedder(selection: LlmConfigSelection): void {
        this.selectedEmbedder.set(typeof selection === 'number' ? selection : null);
    }

    private reloadEmbeddingConfigs(): void {
        this.binnedModelConfigs.load('embedding', true).pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.embeddingConfigStorage
            .getAllConfigs(true)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (configs) => this.reloadedEmbeddingConfigIds.set(new Set(configs.map((config) => config.id))),
                error: () => this.toastService.error('Failed to load embedding model configurations.'),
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

    protected cardDisabled(rag: Rag): boolean {
        return !!rag.disabled || (this.isKnowledgeTourLockingNaive() && rag.value !== 'naive');
    }

    protected readonly RAG_TYPES = RAG_TYPES;
    protected readonly CREATE_KNOWLEDGE_TOUR_ANCHORS = CREATE_KNOWLEDGE_TOUR_ANCHORS;
}
