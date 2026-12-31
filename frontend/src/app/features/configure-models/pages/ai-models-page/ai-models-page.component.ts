import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    DOCUMENT,
    effect,
    ElementRef,
    inject,
    Injector,
    OnInit,
    signal,
    untracked,
    viewChild,
    viewChildren,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router } from '@angular/router';
import {
    AppSvgIconComponent,
    AuthorshipDetailsDialogService,
    AuthorshipDetailsSource,
    ButtonComponent,
    CheckboxComponent,
    dialogShellConfig,
    FetchErrorStateComponent,
    LoadingSpinnerComponent,
    ModelConfigDialogComponent,
    ModelConfigDialogData,
    ModelConfigKind,
} from '@shared/components';
import { PROVIDER_ICON_PATHS } from '@shared/constants';
import { HasPermissionDirective } from '@shared/directives';
import {
    ActionCode,
    BulkDeleteGroup,
    BulkDeleteLabel,
    BulkDeleteOutcome,
    DecisionConfig,
    LlmLibraryModel,
    LlmLibraryProviderGroup,
    ModelTypes,
    ResourceCode,
} from '@shared/models';
import {
    BinnedModelConfigsService,
    BulkDeleteService,
    DecisionConfigStorageService,
    DefaultModelsStorageService,
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    LLMLibraryService,
    NO_MODEL,
} from '@shared/services';
import { getProviderHeadingIcon, getProviderIconPath, providerDisplayName, takeQueryParams } from '@shared/utils';
import { forkJoin, Observable, of } from 'rxjs';
import { catchError, finalize, tap } from 'rxjs/operators';

import { LoadingState } from '../../../../core/enums/loading-state.enum';
import { AI_MODELS_DEFAULTS_FRAGMENT } from '../../../../core/guards/settings.guard';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { DefaultLlmsSectionComponent } from '../../components/default-llms-section/default-llms-section.component';
import {
    LlmLibraryCardComponent,
    LlmLibraryCardViewDetailsEvent,
} from '../../components/llm-library-card/llm-library-card.component';
import { LlmLibraryHeaderComponent } from '../../components/llm-library-header/llm-library-header.component';
import {
    RealtimeConfigDialogComponent,
    RealtimeConfigDialogData,
} from '../../components/realtime-config-dialog/realtime-config-dialog.component';
import { RealtimeConfig, RealtimeProvider } from '../../components/realtime-config-form/realtime-config-form.component';
import { DEFAULT_LLMS_CARDS } from '../../constants/default-llms-cards.constant';
import { AI_MODELS_SECTION_TITLES } from '../../constants/llm-library-capabilities.constant';
import {
    LibraryCard,
    LibraryLoadKey,
    LibraryProviderGroup,
    LibrarySection,
    LibrarySectionError,
    LibrarySectionKey,
    VoiceProvider,
} from '../../models/llm-library.model';
import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import {
    llmLibraryBulkDeleteGroups,
    LlmLibraryBulkDeleteSource,
    llmLibrarySelectionKey,
    LlmLibrarySelectionKind,
} from '../../utils/llm-library-bulk-delete.util';
import {
    compareProviderCreationOrder,
    LLM_LIBRARY_CARD_GAP,
    llmLibraryCardsPerRow,
    packLlmLibraryRows,
    providerCreationOrder,
} from '../../utils/llm-library-layout.util';

/** Realtime (voice) configs have no tags, temperature or deprecation, so the shared card shows only their names. */
function toVoiceCardModel(config: RealtimeConfig): LlmLibraryModel {
    return {
        id: config.id,
        customName: config.custom_name,
        modelName: config.model_name,
        tags: [],
        temperature: null,
        usedByCount: null,
        configType: ModelTypes.REALTIME,
        needsReview: config.needs_review,
        reviewReasons: config.review_reasons,
    };
}

/** `llmConfigName` is the LLM config an LLM-provider config answers with; the card does not show `configType`. */
function toDecisionCardModel(config: DecisionConfig, llmConfigName: string | undefined): LlmLibraryModel {
    return {
        id: config.id,
        customName: config.custom_name,
        modelName: config.provider === 'llm' ? `LLM: ${llmConfigName ?? 'not set'}` : (config.model_name ?? NO_MODEL),
        tags: [],
        temperature: null,
        usedByCount: null,
        configType: ModelTypes.LLM,
        needsReview: config.needs_review,
        reviewReasons: config.review_reasons,
    };
}

/** No load has failed: a fresh record each time, since a load fills its own in as its sources fail. */
function noLoadErrors(): Record<LibraryLoadKey, boolean> {
    return {
        llm: false,
        embedding: false,
        openai: false,
        elevenlabs: false,
        gemini: false,
        decision: false,
    };
}

/** A config a `?configType=&configId=` link points at: its name, and how its Edit button opens it. */
interface LinkedConfig {
    name: string;
    open: () => void;
}

/** The voice provider each voice `configType` of a link names. */
const VOICE_CONFIG_TYPES = new Map<string, RealtimeProvider>([
    ['openai-voice', 'openai'],
    ['elevenlabs-voice', 'elevenlabs'],
    ['gemini-voice', 'gemini'],
]);

/** The card type each LLM-library `configType` of a link names. */
const MODEL_CONFIG_TYPES = new Map<string, ModelTypes>([
    ['llm', ModelTypes.LLM],
    ['embedding', ModelTypes.EMBEDDING],
]);

const LLM_BULK_DELETE_LABEL: BulkDeleteLabel = { singular: 'LLM configuration', plural: 'LLM configurations' };
const EMBEDDING_BULK_DELETE_LABEL: BulkDeleteLabel = {
    singular: 'embedding configuration',
    plural: 'embedding configurations',
};
const DECISION_BULK_DELETE_LABEL: BulkDeleteLabel = {
    singular: 'decision model configuration',
    plural: 'decision model configurations',
};

/** A collapsible section of the page: one of the config sections, or Default Models. */
type PageSectionKey = LibrarySectionKey | 'defaults';

/**
 * Settings ▸ AI Models: the organization's LLM, Embeddings, Voice and decision model configs, each a collapsible
 * section of cards grouped by provider, and the Default Models section of per-role defaults.
 */
@Component({
    selector: 'app-ai-models-page',
    imports: [
        FormsModule,
        MatTooltipModule,
        HasPermissionDirective,
        LlmLibraryCardComponent,
        LlmLibraryHeaderComponent,
        DefaultLlmsSectionComponent,
        AppSvgIconComponent,
        ButtonComponent,
        LoadingSpinnerComponent,
        FetchErrorStateComponent,
        CheckboxComponent,
    ],
    templateUrl: './ai-models-page.component.html',
    styleUrls: ['./ai-models-page.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    host: {
        '(document:click)': 'onDocumentClick($event)',
        '(document:keydown.escape)': 'onDocumentEscape($event)',
    },
})
export class AiModelsPageComponent implements OnInit {
    private readonly header = viewChild.required(LlmLibraryHeaderComponent);
    private readonly libraryElement = viewChild<ElementRef<HTMLElement>>('library');
    private readonly sectionsElement = viewChild<ElementRef<HTMLElement>>('sectionList');
    private readonly cardElements = viewChildren(LlmLibraryCardComponent, { read: ElementRef });
    private readonly sectionHeaders = viewChildren<ElementRef<HTMLElement>>('sectionHeader');

    private readonly llmLibraryService = inject(LLMLibraryService);
    private readonly llmConfigStorageService = inject(LlmConfigStorageService);
    private readonly embeddingConfigStorage = inject(EmbeddingConfigStorageService);
    private readonly openaiRealtimeStorage = inject(OpenAIRealtimeConfigStorageService);
    private readonly elevenLabsRealtimeStorage = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly geminiRealtimeStorage = inject(GeminiRealtimeConfigStorageService);
    private readonly decisionConfigStorage = inject(DecisionConfigStorageService);
    private readonly authorshipDetailsDialog = inject(AuthorshipDetailsDialogService);
    private readonly defaultModelsStorageService = inject(DefaultModelsStorageService);
    private readonly binnedModelConfigs = inject(BinnedModelConfigsService);
    private readonly bulkDeleteService = inject(BulkDeleteService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly dialog = inject(Dialog);
    private readonly injector = inject(Injector);
    private readonly permissions = inject(PermissionsService);
    private readonly recycleBinSettings = inject(RecycleBinSettingsService);
    private readonly route = inject(ActivatedRoute);
    private readonly router = inject(Router);
    // `?configType=&configId=`, taken from the URL at init and opened after the first load
    private linkedConfigParams: Partial<Record<'configType' | 'configId', string>> = {};
    private readonly overlayContainer = inject(OverlayContainer);
    private readonly document = inject(DOCUMENT);

    readonly voiceProviders: VoiceProvider[] = [
        {
            key: 'openai',
            name: 'OpenAI',
            deleteLabel: { singular: 'OpenAI realtime configuration', plural: 'OpenAI realtime configurations' },
            storage: this.openaiRealtimeStorage,
        },
        {
            key: 'elevenlabs',
            name: 'ElevenLabs',
            deleteLabel: {
                singular: 'ElevenLabs realtime configuration',
                plural: 'ElevenLabs realtime configurations',
            },
            storage: this.elevenLabsRealtimeStorage,
        },
        {
            key: 'gemini',
            name: 'Gemini',
            deleteLabel: { singular: 'Gemini realtime configuration', plural: 'Gemini realtime configurations' },
            storage: this.geminiRealtimeStorage,
        },
    ];

    public providerGroups = this.llmLibraryService.providerGroups;
    public searchQuery = signal('');
    /** The section the Capabilities filter shows; null shows all of them. */
    public readonly selectedSectionFilter = signal<LibrarySectionKey | null>(null);
    public status = signal<LoadingState>(LoadingState.IDLE);
    public sectionErrors = signal<Record<LibraryLoadKey, boolean>>(noLoadErrors());

    public readonly selectMode = signal(false);
    public readonly selectedKeys = signal<ReadonlySet<string>>(new Set());
    public readonly isDeleting = signal(false);
    /** Count of items `deleteSelected` would actually send, i.e. ids that still resolve against
     *  the same sources it uses — not the raw `selectedKeys` size, which can include stale keys
     *  for items a preview already evicted (see F3). */
    public readonly selectedCount = computed(() => {
        const groups = this.bulkDeleteGroups(this.selectedKeys());
        return groups.reduce((sum, group) => sum + group.items.length, 0);
    });
    public readonly hasSelection = computed(() => this.selectedCount() > 0);
    /** Select mode with nothing ticked yet: a click outside the cards or Escape leaves it. */
    private readonly isSelectModeEmpty = computed(() => this.selectMode() && !this.hasSelection());
    /**
     * Null until measured. The page's own width, which the sections span: measured on the page rather than on the
     * section list, which is not there while loading, so the first cards already get the right count per row.
     */
    private readonly libraryWidth = signal<number | null>(null);

    readonly configTypeSections: { type: ModelTypes; title: string; errorLabel: string; key: 'llm' | 'embedding' }[] = [
        { type: ModelTypes.LLM, title: AI_MODELS_SECTION_TITLES.llm, errorLabel: 'LLM', key: 'llm' },
        {
            type: ModelTypes.EMBEDDING,
            title: AI_MODELS_SECTION_TITLES.embedding,
            errorLabel: 'Embedding',
            key: 'embedding',
        },
    ];

    /** Cards a row holds at the sections' width. */
    protected readonly cardsPerRow = computed(() => llmLibraryCardsPerRow(this.libraryWidth()));

    /** Every config section, before the Capabilities filter and the search. */
    private readonly unfilteredSections = computed(() => this.buildSections(''));
    protected readonly hasAnyCard = computed(() =>
        this.unfilteredSections().some((section) => section.selectionKeys.length > 0)
    );

    /** The sections the search and the Capabilities filter leave. */
    protected readonly sections = computed<LibrarySection[]>(() => {
        const shown = this.selectedSectionFilter();
        return this.buildSections(this.searchQuery().toLowerCase()).filter(
            (section) => shown === null || section.key === shown
        );
    });

    /** Sections opened by the user; all start collapsed, and the state lasts as long as the page. */
    protected readonly expandedSections = signal<ReadonlySet<PageSectionKey>>(new Set());

    /** Default Models has no providers or configs to match: it goes while a search or a filter is on. */
    protected readonly showDefaults = computed(() => !this.searchQuery() && this.selectedSectionFilter() === null);
    /** The search or the filter hides every section. */
    protected readonly hasNoMatches = computed(() => this.sections().length === 0 && !this.showDefaults());

    /** Default role titles per config, by selection key: a card with any shows "Default". */
    protected readonly defaultRoles = computed<ReadonlyMap<string, string[]>>(() => {
        const defaults = this.defaultModelsStorageService.defaultModels();
        const roles = new Map<string, string[]>();
        if (!defaults) return roles;
        for (const card of DEFAULT_LLMS_CARDS) {
            const configId = defaults[card.field];
            if (configId === null) continue;
            const key = llmLibrarySelectionKey(
                card.configType === ModelTypes.EMBEDDING ? 'embedding' : 'llm',
                configId
            );
            roles.set(key, [...(roles.get(key) ?? []), card.title]);
        }
        return roles;
    });
    protected readonly assignedRolesCount = computed(() => {
        const defaults = this.defaultModelsStorageService.defaultModels();
        return defaults ? DEFAULT_LLMS_CARDS.filter((card) => defaults[card.field] !== null).length : 0;
    });
    protected readonly totalRolesCount = DEFAULT_LLMS_CARDS.length;

    /** Keys of every card currently rendered (not hidden behind a section/provider error), collapsed or not. */
    private readonly visibleSelectionKeys = computed<ReadonlySet<string>>(
        () => new Set(this.sections().flatMap((section) => section.selectionKeys))
    );

    public readonly allVisibleSelected = computed(() => {
        const visible = this.visibleSelectionKeys();
        if (visible.size === 0) return false;
        const selected = this.selectedKeys();
        return [...visible].every((key) => selected.has(key));
    });

    private readonly bulkDeleteSources = computed<Record<LlmLibrarySelectionKind, LlmLibraryBulkDeleteSource>>(() => {
        const sources: Record<LlmLibrarySelectionKind, LlmLibraryBulkDeleteSource> = {
            llm: {
                label: LLM_BULK_DELETE_LABEL,
                target: this.llmConfigStorageService,
                configs: this.llmConfigStorageService.configs(),
            },
            embedding: {
                label: EMBEDDING_BULK_DELETE_LABEL,
                target: this.embeddingConfigStorage,
                configs: this.embeddingConfigStorage.configs(),
            },
            openai: this.voiceProviderSource('openai'),
            elevenlabs: this.voiceProviderSource('elevenlabs'),
            gemini: this.voiceProviderSource('gemini'),
            decision: {
                label: DECISION_BULK_DELETE_LABEL,
                target: this.decisionConfigStorage,
                configs: this.decisionConfigStorage.configs(),
            },
        };
        return sources;
    });

    private readonly resizeObserver =
        typeof ResizeObserver === 'undefined'
            ? null
            : new ResizeObserver((entries) => this.libraryWidth.set(entries[entries.length - 1].contentRect.width));
    /**
     * A selection never outlives its cards' visibility: a card the filter, the search or a load error hides is
     * neither counted nor deleted. Collapsed sections still count as shown. Dropping the last ticked card ends
     * select mode, as unticking it does.
     */
    private readonly pruneHiddenSelection = effect(() => {
        const visible = this.visibleSelectionKeys();
        untracked(() => {
            const selected = this.selectedKeys();
            const kept = new Set([...selected].filter((key) => visible.has(key)));
            if (kept.size === selected.size) return;
            this.selectedKeys.set(kept);
            if (this.selectedCount() === 0) this.exitSelectMode();
        });
    });
    /** The page's width, for the cards per row: its element is there from the first render on. */
    private readonly observeLibrary = effect(() => {
        const element = this.libraryElement()?.nativeElement;
        if (element) untracked(() => this.resizeObserver?.observe(element));
    });

    protected readonly cardGap = LLM_LIBRARY_CARD_GAP;
    /** Voice is on (`REALTIME_ENABLED`): otherwise the page has no Voice section and loads no voice configs. */
    protected readonly isRealtimeEnabled = inject(ConfigService).isRealtimeEnabled;
    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;

    constructor() {
        this.destroyRef.onDestroy(() => this.resizeObserver?.disconnect());
    }

    ngOnInit() {
        this.linkedConfigParams = takeQueryParams(this.route, this.router, ['configType', 'configId']);
        if (this.route.snapshot.fragment === AI_MODELS_DEFAULTS_FRAGMENT)
            this.expandedSections.set(new Set(['defaults']));
        this.loadAll();
    }

    protected retrySection(key: LibraryLoadKey): void {
        this.sourceFor(key)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => this.sectionErrors.update((e) => ({ ...e, [key]: false })),
                error: () => this.sectionErrors.update((e) => ({ ...e, [key]: true })),
            });
    }

    /** Reloads the kind's live configs, and the names of its binned ones with them. */
    private sourceFor(key: LibraryLoadKey): Observable<unknown> {
        this.binnedModelConfigs.load(key, true).pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        switch (key) {
            case 'llm':
                return this.llmLibraryService.loadLlmData();
            case 'embedding':
                return this.llmLibraryService.loadEmbeddingData();
            case 'decision':
                // Never from the cache: the review reasons also change with keys, LLM configs and the organization limit.
                return this.decisionConfigStorage.getAllConfigs(true);
            default:
                // Never from the cache: a config restored from the recycle bin is not in it.
                return this.voiceProviders.find((p) => p.key === key)!.storage.getAllConfigs(true);
        }
    }

    private loadAll(): void {
        this.status.set(LoadingState.LOADING);

        const voiceKeys = this.isRealtimeEnabled ? this.voiceProviders.map((p) => p.key) : [];
        const keys: LibraryLoadKey[] = ['llm', 'embedding', ...voiceKeys, 'decision'];
        const errors = noLoadErrors();

        const tracked = keys.map((key) =>
            this.sourceFor(key).pipe(
                catchError(() => {
                    errors[key] = true;
                    return of(null);
                })
            )
        );

        // For the "Default" badges only: the Default Models section shows its own load.
        const defaults = this.defaultModelsStorageService.loadDefaultModels().pipe(catchError(() => of(null)));

        forkJoin([...tracked, defaults])
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => {
                this.sectionErrors.set(errors);
                this.status.set(LoadingState.LOADED);
                this.openLinkedConfig();
            });
    }

    /**
     * `?configType=&configId=` opens that config as its Edit button does. A viewer without that button gets the library
     * searched for it instead. An unknown config is ignored.
     */
    private openLinkedConfig(): void {
        const { configType, configId } = this.linkedConfigParams;
        this.linkedConfigParams = {};
        if (configType == null || configId == null) return;
        const linked = this.findLinkedConfig(configType, Number(configId));
        if (!linked) return;
        if (this.permissions.can(ResourceCode.LlmConfigs, ActionCode.Update)) linked.open();
        else this.searchQuery.set(linked.name);
    }

    private findLinkedConfig(configType: string, id: number): LinkedConfig | null {
        const voiceProviderKey = VOICE_CONFIG_TYPES.get(configType);
        if (voiceProviderKey) {
            const provider = this.voiceProviders.find((candidate) => candidate.key === voiceProviderKey);
            const config = provider?.storage.configs().find((candidate) => candidate.id === id);
            return provider && config
                ? { name: config.custom_name, open: () => this.onEditConfig(provider, config) }
                : null;
        }
        if (configType === 'decision') {
            const config = this.decisionConfigStorage.configs().find((candidate) => candidate.id === id);
            return config ? { name: config.custom_name, open: () => this.onEditDecisionConfig(config) } : null;
        }
        const modelType = MODEL_CONFIG_TYPES.get(configType);
        if (!modelType) return null;
        const model = this.providerGroups()
            .flatMap((group) => group.models)
            .find((candidate) => candidate.configType === modelType && candidate.id === id);
        return model ? { name: model.customName, open: () => this.onEdit(model) } : null;
    }

    onEditConfig(provider: VoiceProvider, config: RealtimeConfig): void {
        this.openRealtimeDialog({ config: config, provider: provider.key });
    }

    /** Opens the same details the LLM and embedding cards show; the dialog closes back to `trigger`. */
    onViewConfigDetails(config: RealtimeConfig, trigger: HTMLElement): void {
        this.authorshipDetailsDialog.open('Configuration Details', config, trigger);
    }

    onDeleteConfig(provider: VoiceProvider, config: RealtimeConfig): void {
        this.bulkDeleteService
            .run(this.singleDeleteGroups(provider.key, config.id))
            .pipe(
                tap((outcomes) => this.refreshAfterDelete(outcomes)),
                tap(() => this.focusAddAfterDelete()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    onEditDecisionConfig(config: DecisionConfig): void {
        this.openModelConfig({ kind: 'decision', configId: config.id });
    }

    onViewDecisionConfigDetails(config: DecisionConfig, trigger: HTMLElement): void {
        this.authorshipDetailsDialog.open('Configuration Details', config, trigger);
    }

    onDeleteDecisionConfig(config: DecisionConfig): void {
        this.bulkDeleteService
            .run(this.singleDeleteGroups('decision', config.id))
            .pipe(
                tap((outcomes) => this.refreshAfterDelete(outcomes)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    protected toggleSection(key: PageSectionKey): void {
        this.expandedSections.update((expanded) => {
            const next = new Set(expanded);
            if (!next.delete(key)) next.add(key);
            return next;
        });
    }

    /** How many of the section's cards are ticked. */
    protected tickedCount(section: LibrarySection): number {
        const selected = this.selectedKeys();
        return section.selectionKeys.filter((key) => selected.has(key)).length;
    }

    /**
     * The section's box ticks all its cards when none is ticked, and unticks them all otherwise. The box is set to
     * match, since a click on a "-" box ticks it in the browser while it should clear.
     */
    protected onSectionCheckboxChange(section: LibrarySection, checkbox: CheckboxComponent): void {
        if (this.isDeleting()) return;
        const tickAll = this.tickedCount(section) === 0;
        checkbox.checked.set(tickAll);
        const next = new Set(this.selectedKeys());
        for (const key of section.selectionKeys) {
            if (tickAll) {
                next.add(key);
            } else {
                next.delete(key);
            }
        }
        this.selectedKeys.set(next);
        if (!tickAll && this.selectedCount() === 0) {
            this.exitSelectMode();
        }
    }

    protected onSearchChange(value: string): void {
        this.searchQuery.set(value);
    }

    protected onSectionFilterChange(value: LibrarySectionKey | null): void {
        this.selectedSectionFilter.set(value);
    }

    /** Opens the create dialog of a section's kind: the catalog dialog, or the Voice one. */
    protected onAdd(key: LibrarySectionKey): void {
        switch (key) {
            case 'llm':
            case 'embedding':
                this.openModelConfig({ kind: key });
                break;
            case 'voice':
                this.openRealtimeDialog({ config: null, provider: 'openai' });
                break;
            case 'decision':
                this.openModelConfig({ kind: 'decision' });
                break;
        }
    }

    public onEdit(model: LlmLibraryModel): void {
        const kinds: Partial<Record<ModelTypes, ModelConfigKind>> = {
            [ModelTypes.LLM]: 'llm',
            [ModelTypes.EMBEDDING]: 'embedding',
        };
        const kind = kinds[model.configType];
        if (kind) this.openModelConfig({ kind, configId: model.id });
    }

    public onViewDetails({ model, trigger }: LlmLibraryCardViewDetailsEvent): void {
        const findDetails: Partial<Record<ModelTypes, () => AuthorshipDetailsSource | undefined>> = {
            [ModelTypes.LLM]: () => this.llmConfigStorageService.configs().find((config) => config.id === model.id),
            [ModelTypes.EMBEDDING]: () =>
                this.embeddingConfigStorage.configs().find((config) => config.id === model.id),
        };
        const details = findDetails[model.configType]?.();
        if (!details) return;
        this.authorshipDetailsDialog.open('Configuration Details', details, trigger);
    }

    public onDelete(model: LlmLibraryModel): void {
        this.bulkDeleteService
            .run(this.singleDeleteGroups(this.kindForModel(model), model.id))
            .pipe(
                tap((outcomes) => this.refreshAfterDelete(outcomes)),
                tap(() => this.focusAddAfterDelete()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    protected enterSelectMode(): void {
        this.selectMode.set(true);
    }

    protected exitSelectMode(): void {
        this.selectMode.set(false);
        this.selectedKeys.set(new Set());
    }

    /** Clears the selection and stays in select mode; the × (`exitSelectMode`) leaves it too. */
    protected clearSelection(): void {
        this.selectedKeys.set(new Set());
    }

    /**
     * Leaves an empty select mode on a click outside the cards and the Select control. Clicks in overlays (the
     * capabilities panel, a card menu, dialogs, tooltips) leave it alone: they belong to what is open above the page.
     * A target already gone from the page (a control the click itself swapped) says nothing about where it landed.
     */
    protected onDocumentClick(event: MouseEvent): void {
        if (!this.isSelectModeEmpty()) return;
        const target = event.target;
        if (!(target instanceof Node) || !target.isConnected) return;
        if (this.overlayContainer.getContainerElement().contains(target)) return;
        if (this.header().containsSelectControl(target)) return;
        if (this.cardElements().some((card) => card.nativeElement.contains(target))) return;
        // A section's box ticks its cards, and its heading only collapses it: neither is a click away.
        if (this.sectionHeaders().some((header) => header.nativeElement.contains(target))) return;
        this.exitSelectMode();
    }

    /**
     * Escape leaves an empty select mode, unless something above the page (a menu, a dialog) takes it. The focus
     * moves to Select only when it had none (on the body) or sat in the sections, whose checkboxes go with select
     * mode; pressed in the search or elsewhere in the toolbar, Escape leaves the focus where it is.
     */
    protected onDocumentEscape(event: Event): void {
        if (!this.isSelectModeEmpty() || event.defaultPrevented) return;
        const target = event.target;
        if (target instanceof Node && this.overlayContainer.getContainerElement().contains(target)) return;
        const focused = this.document.activeElement;
        const focusGoesAway =
            focused === null ||
            focused === this.document.body ||
            !!this.sectionsElement()?.nativeElement.contains(focused);
        this.exitSelectMode();
        if (focusGoesAway) this.header().focusSelect();
    }

    protected toggleSelectAll(): void {
        this.selectedKeys.set(this.allVisibleSelected() ? new Set() : new Set(this.visibleSelectionKeys()));
    }

    protected isCardSelected(card: LibraryCard): boolean {
        return this.selectedKeys().has(card.selectionKey);
    }

    protected onCardSelectedChange(card: LibraryCard, selected: boolean): void {
        if (this.isDeleting()) return;
        this.setSelected(card.kind, card.id, selected);
    }

    protected deleteSelected(): void {
        const groups = this.bulkDeleteGroups(this.selectedKeys());
        if (groups.length === 0) return;

        this.isDeleting.set(true);
        this.bulkDeleteService
            .run(groups)
            .pipe(
                tap((outcomes) => {
                    this.refreshAfterDelete(outcomes);
                    this.exitSelectMode();
                    this.focusAddAfterDelete();
                }),
                finalize(() => this.isDeleting.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    /** The deleted card (or the bulk Delete button, gone with select mode) had the focus: it goes to Create model. */
    private focusAddAfterDelete(): void {
        afterNextRender(() => this.header().focusAddButton(), { injector: this.injector });
    }

    private openModelConfig(data: ModelConfigDialogData): void {
        const dialogRef = this.dialog.open<boolean>(
            ModelConfigDialogComponent,
            dialogShellConfig({ autoFocus: false, data })
        );
        const isLinkedLlmConfig =
            data.kind === 'llm' &&
            this.decisionConfigStorage.configs().some((config) => config.llm_config === data.configId);
        if (!isLinkedLlmConfig) return;
        // What needs review in an LLM config is also a reason of each decision model config linked to it.
        dialogRef.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((saved) => {
            if (saved) this.reloadDecisionConfigs();
        });
    }

    private openRealtimeDialog(data: RealtimeConfigDialogData): void {
        this.dialog.open(RealtimeConfigDialogComponent, dialogShellConfig({ data }));
    }

    /**
     * LLM, Embeddings, Voice and Decision models. `query` (lower case, empty for all) narrows the cards by name,
     * model or provider; while it does, a section left with no card and no error is left out.
     */
    private buildSections(query: string): LibrarySection[] {
        const errors = this.sectionErrors();
        const cardsPerRow = this.cardsPerRow();
        const modelGroups = this.searchedModelGroups(query);
        const sections = this.configTypeSections.map(({ type, title, errorLabel, key }) => {
            if (errors[key]) {
                return this.buildSection(
                    key,
                    title,
                    [{ key, title: `Failed to load ${errorLabel} configurations` }],
                    [],
                    cardsPerRow
                );
            }
            const createdAt = this.configCreationTimes(type);
            const groups = modelGroups
                .filter((group) => group.configType === type)
                .map((group) => this.toModelGroup(group, createdAt));
            return this.buildSection(key, title, [], groups, cardsPerRow);
        });

        if (this.isRealtimeEnabled) {
            const voice = this.searchedVoiceProviders(query);
            sections.push(
                this.buildSection(
                    'voice',
                    AI_MODELS_SECTION_TITLES.voice,
                    voice
                        .filter(({ hasError }) => hasError)
                        .map(({ provider }) => ({
                            key: provider.key,
                            title: `Failed to load ${provider.name} realtime configurations`,
                        })),
                    voice
                        .filter(({ hasError, configs }) => !hasError && configs.length > 0)
                        .map(({ provider, configs }) => this.toVoiceGroup(provider, configs)),
                    cardsPerRow
                )
            );
        }

        const decisionHasError = errors.decision;
        sections.push(
            this.buildSection(
                'decision',
                AI_MODELS_SECTION_TITLES.decision,
                decisionHasError ? [{ key: 'decision', title: 'Failed to load decision model configurations' }] : [],
                decisionHasError ? [] : this.toDecisionGroups(this.searchedDecisionCards(query)),
                cardsPerRow
            )
        );

        return sections.filter((section) => !query || section.errors.length > 0 || section.selectionKeys.length > 0);
    }

    private searchedModelGroups(query: string): LlmLibraryProviderGroup[] {
        return this.providerGroups()
            .map((group) => ({
                ...group,
                models: group.models.filter(
                    (model) =>
                        !query ||
                        model.customName.toLowerCase().includes(query) ||
                        group.providerName.toLowerCase().includes(query) ||
                        providerDisplayName(group.providerName).toLowerCase().includes(query)
                ),
            }))
            .filter((group) => group.models.length > 0);
    }

    private searchedVoiceProviders(
        query: string
    ): { provider: VoiceProvider; hasError: boolean; configs: RealtimeConfig[] }[] {
        const errors = this.sectionErrors();
        return this.voiceProviders.map((provider) => ({
            provider,
            hasError: errors[provider.key],
            configs: provider.storage
                .configs()
                .filter(
                    (config) =>
                        !query ||
                        config.custom_name.toLowerCase().includes(query) ||
                        `${provider.name} realtime`.toLowerCase().includes(query)
                ),
        }));
    }

    private searchedDecisionCards(query: string): { config: DecisionConfig; model: LlmLibraryModel }[] {
        const llmConfigNames = new Map(
            this.llmConfigStorageService.configs().map((config) => [config.id, config.custom_name])
        );
        return this.decisionConfigStorage
            .configs()
            .map((config) => ({
                config,
                model: toDecisionCardModel(
                    config,
                    config.llm_config === null ? undefined : llmConfigNames.get(config.llm_config)
                ),
            }))
            .filter(
                ({ config, model }) =>
                    !query ||
                    model.customName.toLowerCase().includes(query) ||
                    providerDisplayName(config.provider).toLowerCase().includes(query) ||
                    AI_MODELS_SECTION_TITLES.decision.toLowerCase().includes(query)
            );
    }

    /** Groups in the order their providers were added, packed into rows. */
    private buildSection(
        key: LibrarySectionKey,
        title: string,
        errors: LibrarySectionError[],
        groups: LibraryProviderGroup[],
        cardsPerRow: number
    ): LibrarySection {
        const ordered = [...groups].sort((first, second) => compareProviderCreationOrder(first.order, second.order));
        return {
            key,
            title,
            errors,
            rows: packLlmLibraryRows(ordered, (group) => group.cards.length, cardsPerRow),
            providerList: ordered.flatMap((group) => (group.name === null ? [] : [group.name])).join(', '),
            selectionKeys: ordered.flatMap((group) => group.cards.map((card) => card.selectionKey)),
            needsReviewCount: ordered.reduce(
                (count, group) => count + group.cards.filter((card) => card.model.needsReview).length,
                0
            ),
        };
    }

    /** Creation time of each config of the type, by id (the library models do not carry it). */
    private configCreationTimes(type: ModelTypes): Map<number, string | null> {
        const configs: { id: number; created_at: string | null }[] =
            type === ModelTypes.EMBEDDING
                ? this.embeddingConfigStorage.configs()
                : this.llmConfigStorageService.configs();
        return new Map(configs.map((config) => [config.id, config.created_at]));
    }

    private toModelGroup(group: LlmLibraryProviderGroup, createdAt: Map<number, string | null>): LibraryProviderGroup {
        return {
            id: group.id,
            name: providerDisplayName(group.providerName),
            ...getProviderHeadingIcon(group.providerName, group.providerIconPath),
            order: providerCreationOrder(
                group.models.map((model) => ({ id: model.id, createdAt: createdAt.get(model.id) ?? null }))
            ),
            cards: group.models.map((model) => {
                const kind = this.kindForModel(model);
                return {
                    selectionKey: llmLibrarySelectionKey(kind, model.id),
                    kind,
                    id: model.id,
                    model,
                    edit: () => this.onEdit(model),
                    remove: () => this.onDelete(model),
                    viewDetails: (trigger: HTMLElement) => this.onViewDetails({ model, trigger }),
                };
            }),
        };
    }

    private toVoiceGroup(provider: VoiceProvider, configs: RealtimeConfig[]): LibraryProviderGroup {
        return {
            id: `voice-${provider.key}`,
            name: provider.name,
            ...getProviderHeadingIcon(
                provider.name,
                PROVIDER_ICON_PATHS[provider.key] ?? PROVIDER_ICON_PATHS['default']
            ),
            order: providerCreationOrder(configs.map((config) => ({ id: config.id, createdAt: config.created_at }))),
            cards: configs.map((config) => ({
                selectionKey: llmLibrarySelectionKey(provider.key, config.id),
                kind: provider.key,
                id: config.id,
                model: toVoiceCardModel(config),
                edit: () => this.onEditConfig(provider, config),
                remove: () => this.onDeleteConfig(provider, config),
                viewDetails: (trigger: HTMLElement) => this.onViewConfigDetails(config, trigger),
            })),
        };
    }

    /** One group per provider the cards' configs name, also one the catalog no longer has. */
    private toDecisionGroups(cards: { config: DecisionConfig; model: LlmLibraryModel }[]): LibraryProviderGroup[] {
        const providers = [...new Set(cards.map(({ config }) => config.provider))];
        return providers.map((provider) => {
            const providerCards = cards.filter(({ config }) => config.provider === provider);
            return {
                id: `decision-${provider}`,
                name: provider ? providerDisplayName(provider) : 'No provider',
                ...getProviderHeadingIcon(provider, getProviderIconPath(provider)),
                order: providerCreationOrder(
                    providerCards.map(({ config }) => ({ id: config.id, createdAt: config.created_at }))
                ),
                cards: providerCards.map(({ config, model }) => ({
                    selectionKey: llmLibrarySelectionKey('decision', config.id),
                    kind: 'decision',
                    id: config.id,
                    model,
                    edit: () => this.onEditDecisionConfig(config),
                    remove: () => this.onDeleteDecisionConfig(config),
                    viewDetails: (trigger: HTMLElement) => this.onViewDecisionConfigDetails(config, trigger),
                })),
            };
        });
    }

    private kindForModel(model: LlmLibraryModel): LlmLibrarySelectionKind {
        return model.configType === ModelTypes.EMBEDDING ? 'embedding' : 'llm';
    }

    private voiceProviderSource(key: RealtimeProvider): LlmLibraryBulkDeleteSource {
        const provider = this.voiceProviders.find((candidate) => candidate.key === key)!;
        return { label: provider.deleteLabel, target: provider.storage, configs: provider.storage.configs() };
    }

    private bulkDeleteGroups(selectionKeys: ReadonlySet<string>): BulkDeleteGroup[] {
        return llmLibraryBulkDeleteGroups(
            selectionKeys,
            this.bulkDeleteSources(),
            this.recycleBinSettings.retentionDays()
        );
    }

    private singleDeleteGroups(kind: LlmLibrarySelectionKind, id: number): BulkDeleteGroup[] {
        return this.bulkDeleteGroups(new Set([llmLibrarySelectionKey(kind, id)]));
    }

    /** Unticking the last selected card ends select mode; entering it from the Select menu starts at 0 and stays. */
    private setSelected(kind: LlmLibrarySelectionKind, id: number, selected: boolean): void {
        const key = llmLibrarySelectionKey(kind, id);
        const next = new Set(this.selectedKeys());
        if (selected) {
            next.add(key);
        } else {
            next.delete(key);
        }
        this.selectedKeys.set(next);
        if (!selected && this.selectedCount() === 0) {
            this.exitSelectMode();
        }
    }

    /**
     * A binned config stays linked where it is used, so default roles keep it, and pickers name it as binned. Only a
     * decision model config changes: the server adds a review reason once its linked LLM config is in the recycle bin.
     */
    private refreshAfterDelete(outcomes: BulkDeleteOutcome[]): void {
        this.nameAsBinned(outcomes);
        const deletedLlmConfig = outcomes.some(
            (outcome) =>
                outcome.group.target === this.llmConfigStorageService && (outcome.response?.deleted_count ?? 0) > 0
        );
        if (deletedLlmConfig) this.reloadDecisionConfigs();
    }

    private nameAsBinned(outcomes: BulkDeleteOutcome[]): void {
        const sources = this.bulkDeleteSources();
        const kinds = Object.keys(sources) as LlmLibrarySelectionKind[];
        for (const { group, response } of outcomes) {
            const kind = kinds.find((candidate) => sources[candidate].target === group.target);
            const deletedIds = new Set(response?.deleted_ids);
            if (kind && deletedIds.size > 0) {
                this.binnedModelConfigs.add(
                    kind,
                    group.items.filter(({ id }) => deletedIds.has(id))
                );
            }
        }
    }

    private reloadDecisionConfigs(): void {
        this.decisionConfigStorage
            .getAllConfigs(true)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                error: () => {},
            });
    }
}
