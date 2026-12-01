import { Component, computed, DestroyRef, effect, inject, untracked, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import {
    ButtonComponent,
    ConfirmationDialogService,
    RadioButtonComponent,
    SelectComponent,
    SelectItem,
} from '@shared/components';
import {
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_CHUNK_STRATEGY,
    DEFAULT_NAIVE_SEARCH_LIMIT,
    DEFAULT_NAIVE_SIMILARITY_THRESHOLD,
} from '@shared/constants';
import { ChunkStrategyPreference, idInOrg, KnowledgeDefaults } from '@shared/models';
import { EmbeddingConfigStorageService } from '@shared/services';
import { maxChunkOverlap, minChunkSizeForOverlap } from '@shared/utils';

import { ActiveOrgService } from '../../../../../../../services/auth/active-org.service';
import { UserPreferencesService } from '../../../../../../../services/auth/user-preferences.service';
import { NewKnowledgeDefaultsService } from '../../../../../../../services/new-knowledge-defaults.service';
import { ToastService } from '../../../../../../../services/notifications';
import { confirmResetToDefaults } from '../../settings-section/confirm-reset-to-defaults';
import { NumberPreference, SettingsNumberInputComponent } from '../../settings-section/settings-number-input.component';
import { SettingsRowComponent } from '../../settings-section/settings-row.component';
import { SettingsSectionComponent } from '../../settings-section/settings-section.component';

type KnowledgeNumberKey = 'chunk_size' | 'chunk_overlap' | 'search_limit' | 'similarity_threshold';

/** The ranges a document config accepts. */
const MIN_CHUNK_SIZE = 20;
const MAX_CHUNK_SIZE = 8000;
const MIN_CHUNK_OVERLAP = 0;
const MAX_CHUNK_OVERLAP = 1000;

const CHUNK_SIZE: NumberPreference<'chunk_size'> = {
    key: 'chunk_size',
    label: 'Chunk size',
    hint: 'Tokens or characters in one chunk, as the strategy counts them',
    appDefault: DEFAULT_CHUNK_SIZE,
    min: MIN_CHUNK_SIZE,
    max: MAX_CHUNK_SIZE,
    stepSize: 100,
};

const CHUNK_OVERLAP: NumberPreference<'chunk_overlap'> = {
    key: 'chunk_overlap',
    label: 'Chunk overlap',
    hint: 'Tokens or characters two neighboring chunks share',
    appDefault: DEFAULT_CHUNK_OVERLAP,
    min: MIN_CHUNK_OVERLAP,
    max: MAX_CHUNK_OVERLAP,
    stepSize: 10,
};

/** The ranges and app defaults of a naive RAG search config; the threshold as the knowledge search shows it, 0 to 1. */
const SEARCH_PREFERENCES: readonly NumberPreference<KnowledgeNumberKey>[] = [
    {
        key: 'search_limit',
        label: 'Search limit',
        hint: 'The most chunks a new knowledge search returns',
        appDefault: DEFAULT_NAIVE_SEARCH_LIMIT,
        min: 1,
        max: 1000,
    },
    {
        key: 'similarity_threshold',
        label: 'Similarity threshold',
        hint: 'How close a chunk must be to the question to be returned. Lower returns more',
        appDefault: DEFAULT_NAIVE_SIMILARITY_THRESHOLD,
        min: 0,
        max: 1,
        allowDecimal: true,
        stepSize: 0.01,
    },
];

const NUMBER_KEYS: readonly KnowledgeNumberKey[] = [
    'chunk_size',
    'chunk_overlap',
    'search_limit',
    'similarity_threshold',
];

/**
 * Settings → Knowledge: the embedder and chunk settings a new RAG starts with in the active org, and the settings a
 * new knowledge search starts with. Its preferences are stored in the `knowledge` section; "Reset to defaults" in the
 * header clears them all at once.
 */
@Component({
    selector: 'app-knowledge-section',
    templateUrl: './knowledge-section.component.html',
    styleUrls: ['./knowledge-section.component.scss'],
    imports: [
        ReactiveFormsModule,
        ButtonComponent,
        RadioButtonComponent,
        SelectComponent,
        SettingsNumberInputComponent,
        SettingsSectionComponent,
        SettingsRowComponent,
    ],
})
export class KnowledgeSectionComponent {
    private readonly embedderPicker = viewChild.required<SelectComponent>('embedderPicker');

    // Declared first: the fields below read them as they are created.
    private readonly preferencesService = inject(UserPreferencesService);
    private readonly activeOrgService = inject(ActiveOrgService);
    private readonly knowledgeDefaults = inject(NewKnowledgeDefaultsService);
    private readonly embeddingConfigStorage = inject(EmbeddingConfigStorageService);
    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);

    protected readonly knowledge = this.preferencesService.section('knowledge');

    /** The org's embedders, after "None": a new RAG then starts with no embedder picked. */
    protected readonly embedderItems = computed<SelectItem<number | null>[]>(() => [
        { name: this.noEmbedderLabel, value: null },
        ...this.embeddingConfigStorage.configs().map((config) => ({ name: config.custom_name, value: config.id })),
    ]);

    /** The user's embedder for the active org while the org still has it; one it no longer has shows as "None". */
    private readonly ownEmbedder = computed(() =>
        this.knowledgeDefaults.embedderAmong(this.embeddingConfigStorage.configs().map((config) => config.id))
    );

    /** Whether anything in the section differs from its default, so "Reset to defaults" has something to do. */
    protected readonly hasOverrides = computed(
        () =>
            this.ownEmbedder() !== null ||
            this.knowledge().chunk_strategy !== null ||
            NUMBER_KEYS.some((key) => this.knowledge()[key] !== null)
    );

    /** The chunk size stays at least twice the overlap in effect, so the server can create document configs with both. */
    protected readonly chunkSize = computed<NumberPreference<'chunk_size'>>(() => {
        const min = Math.max(MIN_CHUNK_SIZE, minChunkSizeForOverlap(this.effectiveOverlap()));
        if (min === MIN_CHUNK_SIZE) return CHUNK_SIZE;
        return {
            ...CHUNK_SIZE,
            min,
            rangeError: `Enter a value from ${min} to ${MAX_CHUNK_SIZE}, at least twice the chunk overlap`,
        };
    });

    /** The overlap stays at most half of the chunk size in effect. */
    protected readonly chunkOverlap = computed<NumberPreference<'chunk_overlap'>>(() => {
        const max = Math.min(MAX_CHUNK_OVERLAP, maxChunkOverlap(this.effectiveSize()));
        if (max === MAX_CHUNK_OVERLAP) return CHUNK_OVERLAP;
        return {
            ...CHUNK_OVERLAP,
            max,
            rangeError: `Enter a value from ${MIN_CHUNK_OVERLAP} to ${max}, at most half of the chunk size`,
        };
    });

    private readonly effectiveSize = computed(() =>
        this.knowledgeDefaults.chunkSizeInEffect(this.knowledge().chunk_size)
    );
    private readonly effectiveOverlap = computed(() =>
        this.knowledgeDefaults.chunkOverlapInEffect(this.knowledge().chunk_overlap)
    );

    /** Shows the active org's embedder; also brings the picker back after a failed save. */
    private readonly showOwnEmbedder = effect(() => {
        const embedderId = this.ownEmbedder();
        untracked(() => this.embedder.setValue(embedderId, { emitEvent: false }));
    });

    protected readonly embedder = new FormControl<number | null>(null);
    protected readonly noEmbedderLabel = 'None';
    protected readonly strategyOptions: { value: ChunkStrategyPreference; label: string }[] = [
        { value: 'token', label: 'Token' },
        { value: 'character', label: 'Character' },
    ];
    protected readonly defaultStrategy = DEFAULT_CHUNK_STRATEGY;
    protected readonly searchPreferences = SEARCH_PREFERENCES;

    constructor() {
        this.embedder.valueChanges.pipe(takeUntilDestroyed()).subscribe((embedderId) => this.saveEmbedder(embedderId));
        this.embeddingConfigStorage
            .getAllConfigs()
            .pipe(takeUntilDestroyed())
            .subscribe({ error: () => this.toastService.error('Failed to load embedding configs.') });
    }

    /** Token, the app default, is stored as `null`, so the section keeps following the app default. */
    protected saveStrategy(value: unknown): void {
        if (value !== 'token' && value !== 'character') return;
        const strategy = value === DEFAULT_CHUNK_STRATEGY ? null : value;
        if (strategy !== this.knowledge().chunk_strategy) {
            this.preferencesService.patchSection('knowledge', { chunk_strategy: strategy });
        }
    }

    /**
     * A value out of its range never arrives here, but a reset can: the app default of the size or the overlap may not
     * fit the other one's stored value. Such a reset is not saved, and the field says why.
     */
    protected saveNumber(key: KnowledgeNumberKey, value: number | null): void {
        const next = { ...this.knowledge(), [key]: value };
        if (!this.knowledgeDefaults.fitsChunkSize(next.chunk_size, next.chunk_overlap)) return;
        this.preferencesService.patchSection('knowledge', { [key]: value });
    }

    protected confirmReset(): void {
        confirmResetToDefaults(
            this.confirmationDialog,
            'New RAGs start with no embedder picked and the app default chunk settings, and new knowledge searches with the app default settings again.'
        )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.resetToDefaults());
    }

    /** Clears every setting in one save; of the embedders only the active org's one, as picking "None" does. */
    private resetToDefaults(): void {
        const orgId = this.activeOrgService.activeOrgId();
        const change: { -readonly [K in keyof KnowledgeDefaults]?: KnowledgeDefaults[K] } = { chunk_strategy: null };
        for (const key of NUMBER_KEYS) change[key] = null;
        if (orgId !== null) change.embedder_id = { [orgId]: null };
        this.preferencesService.patchSection('knowledge', change);
        // "Reset to defaults" hides now; without this the focus would drop to the top of the page.
        this.embedderPicker().triggerBtn.nativeElement.focus();
    }

    /** Only the active org's entry is sent: the server keeps the other orgs' ones. `null` clears it. */
    private saveEmbedder(embedderId: number | null): void {
        const orgId = this.activeOrgService.activeOrgId();
        if (orgId === null || embedderId === idInOrg(this.knowledge().embedder_id, orgId)) return;
        this.preferencesService.patchSection('knowledge', { embedder_id: { [orgId]: embedderId } });
    }
}
