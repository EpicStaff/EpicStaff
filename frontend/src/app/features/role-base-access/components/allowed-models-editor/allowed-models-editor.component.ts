import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { DecimalPipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, inject, linkedSignal, OnInit, signal, WritableSignal } from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import {
    AppSvgIconComponent,
    ButtonComponent,
    CheckboxComponent,
    HintMessageComponent,
    LoadingSpinnerComponent,
    SearchComponent,
    TabButtonComponent,
    ToggleSwitchComponent,
    UnsavedChangesDialogService,
    WarningNoteComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { getProviderHeadingIcon, getProviderIconPath, pluralize } from '@shared/utils';
import { catchError, debounceTime, filter, finalize, forkJoin, map, Observable, of } from 'rxjs';

import { wasHandledByForbiddenInterceptor } from '../../../../core/interceptors/forbidden-interceptor-handled.util';
import { ToastService } from '../../../../services/notifications';
import {
    ModelPolicyKind,
    ModelPolicyProvider,
    ModelPolicyTier,
    OrganizationModelPolicy,
} from '../../models/model-policy.model';
import { AdminOrganizationsService } from '../../services/admin/organizations.service';
import { rbacErrorMessage } from '../../utils';
import { AllowedModelsSelection, ProviderSelectionState } from './allowed-models-selection';

export interface AllowedModelsEditorData {
    organizationId: number;
    organizationName: string;
    tier: ModelPolicyTier;
}

interface KindTab {
    kind: ModelPolicyKind;
    label: string;
    restricted: boolean;
    selected: number;
    total: number;
}

interface ModelRow {
    name: string;
    selected: boolean;
}

interface ProviderGroup {
    provider: string;
    label: string;
    /** The provider box's name: it has no visible label of its own. */
    selectAllLabel: string;
    /** The id of the model list, for the header's `aria-controls`. */
    listId: string;
    icon: string;
    isTinted: boolean;
    state: ProviderSelectionState;
    selected: number;
    total: number;
    expanded: boolean;
    /** While searching: how many of its models match, e.g. "37 matches". */
    matchLabel: string | null;
    /** Empty while collapsed: a closed group renders no rows. */
    models: ModelRow[];
}

/** A provider the "Hide providers with no selected models" filter keeps, and those of its models the search keeps. */
interface ProviderMatch {
    provider: ModelPolicyProvider;
    models: string[];
}

/** The two lists of one kind, both loaded on open. */
interface KindState {
    providers: ModelPolicyProvider[];
    selection: AllowedModelsSelection;
    /** `toValue()` as loaded, to tell whether anything changed. */
    savedValue: string;
}

const KINDS: ModelPolicyKind[] = ['llm', 'embedding'];
const KIND_NOUNS: Record<ModelPolicyKind, string> = { llm: 'LLM', embedding: 'embedding' };
const TIER_TITLES: Record<ModelPolicyTier, string> = { granted: 'Granted models', enabled: 'Enabled models' };
/** A search opens the groups it matched only from this many characters on... */
const SEARCH_EXPAND_MIN_LENGTH = 2;
/** ...and only up to this many matching models in all: thousands of rows at once freeze the editor. */
const SEARCH_EXPAND_MAX_MATCHES = 200;
/** Filtering some 3,000 models waits until typing pauses this long. */
const SEARCH_DEBOUNCE_MS = 200;
const NOT_GRANTED_REASON = 'Not in the granted models.';
const ENABLED_LIST_FIELDS = KINDS.map((kind) => `enabled_${kind}_models`);

/** The id of the editor's title, which names the dialog. */
export const ALLOWED_MODELS_EDITOR_TITLE_ID = 'allowed-models-editor-title';

/**
 * Edits one tier's lists, both kinds at once: a tab per kind, providers as collapsed groups with a tri-state box, and
 * one save for the two lists of the tier.
 */
@Component({
    selector: 'app-allowed-models-editor',
    templateUrl: './allowed-models-editor.component.html',
    styleUrls: ['./allowed-models-editor.component.scss'],
    imports: [
        AppSvgIconComponent,
        ButtonComponent,
        CheckboxComponent,
        DecimalPipe,
        EnterSubmitDirective,
        HintMessageComponent,
        LoadingSpinnerComponent,
        SearchComponent,
        TabButtonComponent,
        ToggleSwitchComponent,
        WarningNoteComponent,
    ],
})
export class AllowedModelsEditorComponent implements OnInit {
    // first: the field initialisers below read it
    protected readonly data = inject<AllowedModelsEditorData>(DIALOG_DATA);

    protected readonly policy = signal<OrganizationModelPolicy | null>(null);
    protected readonly kinds = signal<Record<ModelPolicyKind, KindState> | null>(null);
    protected readonly isLoading = signal(true);
    protected readonly isSaving = signal(false);
    protected readonly activeKind = signal<ModelPolicyKind>('llm');
    /** What the search field shows; the list follows `appliedSearchTerm`. */
    protected readonly searchTerm = signal('');
    private readonly appliedSearchTerm = toSignal(
        toObservable(this.searchTerm).pipe(debounceTime(SEARCH_DEBOUNCE_MS)),
        { initialValue: '' }
    );
    private readonly normalizedSearchTerm = computed(() => this.appliedSearchTerm().trim().toLowerCase());
    /**
     * The ticks when "Hide providers with no selected models" was switched on, null while it is off: a provider whose
     * models are all unticked under the filter stays in view until the filter is switched on again.
     */
    private readonly selectedSnapshot = signal<Record<ModelPolicyKind, AllowedModelsSelection> | null>(null);
    protected readonly hidesUnselectedProviders = computed(() => this.selectedSnapshot() !== null);
    /** `kind:provider` of the groups the user opened. */
    private readonly expandedGroups = signal<ReadonlySet<string>>(new Set());
    /** `kind:provider` of the groups the user closed among those the search opened; a new term opens them again. */
    private readonly collapsedInSearch = linkedSignal<string, ReadonlySet<string>>({
        source: this.normalizedSearchTerm,
        computation: () => new Set(),
    });
    /** Bumped after each change to a selection, which is mutable. */
    private readonly selectionVersion = signal(0);
    /** Per kind: how many stored enabled models restricting it ticked; 0 once restriction is switched off. */
    private readonly seededCounts = signal<Partial<Record<ModelPolicyKind, number>>>({});

    protected readonly tabs = computed<KindTab[]>(() => {
        this.selectionVersion();
        const kinds = this.kinds();
        if (!kinds) return [];
        return KINDS.map((kind) => ({
            kind,
            label: kind === 'llm' ? 'LLM models' : 'Embedding models',
            restricted: kinds[kind].selection.restricted,
            selected: kinds[kind].selection.selectedCount,
            total: kinds[kind].selection.total,
        }));
    });
    protected readonly activeTab = computed(() => this.tabs().find((tab) => tab.kind === this.activeKind()) ?? null);
    protected readonly activeProviderCount = computed(() => this.kinds()?.[this.activeKind()].providers.length ?? 0);
    protected readonly restrictHint = computed(() => {
        const noun = KIND_NOUNS[this.activeKind()];
        return this.data.tier === 'granted'
            ? `When off, this organization can use every ${noun} model in the catalog, including models added later.`
            : `When off, this organization can use every granted ${noun} model.`;
    });
    /**
     * The providers of the active kind the filter keeps (those with a model ticked in its snapshot) and the search
     * matched, each with all its models the search keeps, ticked or not.
     */
    private readonly matches = computed<ProviderMatch[]>(() => {
        this.selectionVersion();
        const kinds = this.kinds();
        if (!kinds) return [];
        const kind = this.activeKind();
        const term = this.normalizedSearchTerm();
        const snapshot = this.selectedSnapshot()?.[kind] ?? null;

        return kinds[kind].providers.flatMap((provider) => {
            if (snapshot && snapshot.providerCount(provider.provider) === 0) return [];
            const providerMatches =
                provider.label.toLowerCase().includes(term) || provider.provider.toLowerCase().includes(term);
            const models = provider.models.filter((model) => providerMatches || model.toLowerCase().includes(term));
            return models.length === 0 && term ? [] : [{ provider, models }];
        });
    });
    /** A narrow enough search opens every group it found something in; a broader one leaves them to the user. */
    private readonly searchOpensGroups = computed(() => {
        if (this.normalizedSearchTerm().length < SEARCH_EXPAND_MIN_LENGTH) return false;
        const matchCount = this.matches().reduce((sum, match) => sum + match.models.length, 0);
        return matchCount <= SEARCH_EXPAND_MAX_MATCHES;
    });
    protected readonly groups = computed<ProviderGroup[]>(() => {
        this.selectionVersion();
        const kinds = this.kinds();
        if (!kinds) return [];
        const kind = this.activeKind();
        const selection = kinds[kind].selection;
        const isSearching = this.normalizedSearchTerm() !== '';
        const searchOpens = this.searchOpensGroups();
        const toggled = searchOpens ? this.collapsedInSearch() : this.expandedGroups();

        return this.matches().map(({ provider, models }) => {
            // the toggled groups are the closed ones while the search opens the rest, else the opened ones
            const isExpanded = searchOpens !== toggled.has(groupKey(kind, provider.provider));
            return {
                provider: provider.provider,
                label: provider.label,
                selectAllLabel: `Select all ${provider.label} models`,
                listId: `allowed-models-${kind}-${provider.provider}`,
                ...getProviderHeadingIcon(provider.provider, getProviderIconPath(provider.provider)),
                state: selection.providerState(provider.provider),
                selected: selection.providerCount(provider.provider),
                total: provider.models.length,
                expanded: isExpanded,
                matchLabel: isSearching ? pluralize(models.length, 'match', 'matches') : null,
                models: isExpanded
                    ? models.map((name) => ({ name, selected: selection.isSelected(provider.provider, name) }))
                    : [],
            };
        });
    });
    protected readonly hasChanges = computed(() => {
        this.selectionVersion();
        const kinds = this.kinds();
        return (
            !!kinds && KINDS.some((kind) => JSON.stringify(kinds[kind].selection.toValue()) !== kinds[kind].savedValue)
        );
    });
    /** Granted tier only: how many of the stored enabled models the pending granted lists would remove. */
    private readonly enabledModelsRemoved = computed(() => {
        this.selectionVersion();
        const policy = this.policy();
        const kinds = this.kinds();
        if (this.data.tier !== 'granted' || !policy || !kinds) return 0;
        return KINDS.reduce((sum, kind) => {
            const selection = kinds[kind].selection;
            if (!selection.restricted) return sum;
            const enabled = policy[`enabled_${kind}_models`] ?? [];
            return sum + enabled.filter((entry) => !selection.isSelected(entry.provider, entry.model)).length;
        }, 0);
    });

    protected readonly noneSelectedWarning = computed(() => {
        const tab = this.activeTab();
        if (!tab?.restricted || tab.selected > 0) return null;
        const noun = KIND_NOUNS[tab.kind];
        return `No ${noun} models selected: members will not be able to use any ${noun} model.`;
    });
    protected readonly removedWarning = computed(() => {
        const removed = this.enabledModelsRemoved();
        return removed > 0
            ? `Saving removes ${pluralize(removed, 'model', 'models')} from this organization's enabled models.`
            : null;
    });
    protected readonly seededNote = computed(() => {
        const seeded = this.seededCounts()[this.activeKind()];
        return seeded
            ? `Started from the ${pluralize(seeded, 'enabled model', 'enabled models')}. Add or remove models as needed.`
            : null;
    });

    protected readonly title = TIER_TITLES[this.data.tier];
    protected readonly titleId = ALLOWED_MODELS_EDITOR_TITLE_ID;

    private readonly dialogRef = inject(DialogRef);
    private readonly organizationsApi = inject(AdminOrganizationsService);
    private readonly unsavedChanges = inject(UnsavedChangesDialogService);
    private readonly toast = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        // closed only from inside (disableClose); Escape asks like Cancel, unless a dropdown took it
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((event) => {
                event.preventDefault();
                this.onCancel();
            });

        const { organizationId, tier } = this.data;
        forkJoin({
            policy: this.organizationsApi.getModelPolicy(organizationId),
            llm: this.organizationsApi.getModelPolicyModels(organizationId, 'llm', tier),
            embedding: this.organizationsApi.getModelPolicyModels(organizationId, 'embedding', tier),
        })
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isLoading.set(false))
            )
            .subscribe({
                next: ({ policy, llm, embedding }) => {
                    this.policy.set(policy);
                    this.kinds.set({
                        llm: this.kindState(llm, policy[`${tier}_llm_models`]),
                        embedding: this.kindState(embedding, policy[`${tier}_embedding_models`]),
                    });
                },
                error: (err: HttpErrorResponse) =>
                    this.toast.error(rbacErrorMessage(err, 'Failed to load allowed models.')),
            });
    }

    protected onCancel(): void {
        // the save's answer decides whether the editor closes
        if (this.isSaving()) return;
        if (!this.hasChanges()) {
            this.dialogRef.close();
            return;
        }
        this.unsavedChanges
            .confirm({
                title: 'Unsaved changes',
                message: 'You have unsaved changes to the allowed models. What would you like to do?',
                saveText: 'Save',
                dontSaveText: "Don't save",
                cancelText: 'Cancel',
                type: 'warning',
                onSave: () => this.save(),
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result === 'save') this.dialogRef.close(true);
                else if (result === 'dont-save') this.dialogRef.close();
            });
    }

    protected onSave(): void {
        if (!this.kinds()) return;
        if (!this.hasChanges()) {
            this.dialogRef.close();
            return;
        }
        this.save()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((saved) => {
                if (saved) this.dialogRef.close(true);
            });
    }

    protected setRestricted(restricted: boolean): void {
        const kind = this.activeKind();
        const selection = this.activeSelection();
        if (!selection) return;
        const seeded = restricted ? this.seedFromEnabled(kind, selection) : 0;
        selection.setRestricted(restricted);
        this.seededCounts.update((counts) => ({ ...counts, [kind]: seeded }));
        this.selectionVersion.update((version) => version + 1);
    }

    protected toggleProvider(provider: string): void {
        this.activeSelection()?.toggleProvider(provider);
        this.selectionVersion.update((version) => version + 1);
    }

    protected toggleModel(provider: string, model: string): void {
        this.activeSelection()?.toggleModel(provider, model);
        this.selectionVersion.update((version) => version + 1);
    }

    protected setHidesUnselectedProviders(on: boolean): void {
        const kinds = this.kinds();
        this.selectedSnapshot.set(
            on && kinds ? { llm: kinds.llm.selection.copy(), embedding: kinds.embedding.selection.copy() } : null
        );
    }

    protected toggleExpanded(provider: string): void {
        const key = groupKey(this.activeKind(), provider);
        const toggled: WritableSignal<ReadonlySet<string>> = this.searchOpensGroups()
            ? this.collapsedInSearch
            : this.expandedGroups;
        toggled.update((expanded) => {
            const next = new Set(expanded);
            if (!next.delete(key)) next.add(key);
            return next;
        });
    }

    /** True once saved; a failure is toasted and leaves the editor open. A call while saving does nothing. */
    private save(): Observable<boolean> {
        const kinds = this.kinds();
        if (!kinds || this.isSaving()) return of(false);
        const llm = kinds.llm.selection.toValue();
        const embedding = kinds.embedding.selection.toValue();
        const update: Partial<OrganizationModelPolicy> =
            this.data.tier === 'granted'
                ? { granted_llm_models: llm, granted_embedding_models: embedding }
                : { enabled_llm_models: llm, enabled_embedding_models: embedding };

        this.isSaving.set(true);
        return this.organizationsApi.updateModelPolicy(this.data.organizationId, update).pipe(
            map((policy) => {
                this.toast.success(savedMessage(this.data.tier, policy));
                return true;
            }),
            catchError((err: unknown) => {
                if (wasHandledByForbiddenInterceptor(err)) return of(false);
                this.toast.error(
                    isNoLongerGranted(err)
                        ? 'Some selected models are no longer granted. Close the editor and open it again.'
                        : rbacErrorMessage(err, 'Failed to save allowed models.')
                );
                return of(false);
            }),
            finalize(() => this.isSaving.set(false))
        );
    }

    /**
     * Granted tier: a kind stored as all models, restricted with nothing ticked, starts from its stored enabled models,
     * which a smaller granted list would otherwise remove. How many it ticked.
     */
    private seedFromEnabled(kind: ModelPolicyKind, selection: AllowedModelsSelection): number {
        const policy = this.policy();
        const enabled = policy?.[`enabled_${kind}_models`];
        if (this.data.tier !== 'granted' || policy?.[`granted_${kind}_models`] !== null || !enabled) return 0;
        if (selection.selectedCount > 0) return 0;
        selection.selectEntries(enabled);
        return selection.selectedCount;
    }

    private activeSelection(): AllowedModelsSelection | null {
        return this.kinds()?.[this.activeKind()].selection ?? null;
    }

    private kindState(
        providers: ModelPolicyProvider[],
        stored: OrganizationModelPolicy['granted_llm_models']
    ): KindState {
        const selection = new AllowedModelsSelection(providers, stored);
        return { providers, selection, savedValue: JSON.stringify(selection.toValue()) };
    }
}

function groupKey(kind: ModelPolicyKind, provider: string): string {
    return `${kind}:${provider}`;
}

function savedMessage(tier: ModelPolicyTier, policy: OrganizationModelPolicy): string {
    const saved = `${TIER_TITLES[tier]} saved.`;
    const pruned = (policy.pruned?.llm ?? 0) + (policy.pruned?.embedding ?? 0);
    return pruned > 0 ? `${saved} Removed ${pluralize(pruned, 'model', 'models')} from the enabled models.` : saved;
}

/** A refused enabled list naming a model that is no longer granted: the editor was opened before a granted change. */
function isNoLongerGranted(err: unknown): boolean {
    if (!(err instanceof HttpErrorResponse) || err.status !== 400) return false;
    const errors = (err.error as { errors?: unknown } | null)?.errors;
    return (
        Array.isArray(errors) &&
        errors.some(
            (fieldError: { field?: unknown; reason?: unknown }) =>
                ENABLED_LIST_FIELDS.includes(String(fieldError.field)) && fieldError.reason === NOT_GRANTED_REASON
        )
    );
}
