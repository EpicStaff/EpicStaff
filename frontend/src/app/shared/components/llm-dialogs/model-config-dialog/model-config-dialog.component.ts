import { _IdGenerator } from '@angular/cdk/a11y';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, DestroyRef, ElementRef, inject, OnInit, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { DEFAULT_STEP_SIZE, INPUT_TOKEN_PRICE_HINT, TOKEN_PRICE_HINT } from '@shared/constants';
import { EnterSubmitDirective } from '@shared/directives';
import { pricePairValidator } from '@shared/form-validators';
import {
    CatalogModel,
    CatalogProvider,
    ConfigFieldError,
    ConfigModelReference,
    CreateEmbeddingConfigRequest,
    DecisionConfig,
    DecisionConfigWrite,
    EmbeddingConfig,
    GetLlmConfigRequest,
    JsonSchema,
    JsonSchemaProperty,
    ModelKind,
    ModelSchemas,
    REASONING_EFFORT_LABELS,
} from '@shared/models';
import {
    BinnedModelConfigsService,
    DecisionConfigStorageService,
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    ModelCatalogService,
    SecretsStorageService,
} from '@shared/services';
import {
    deepEqual,
    extractFieldErrors,
    extractHttpErrorMessage,
    isClientError,
    perMillionToPerToken,
    perTokenToPerMillion,
    trackPickedSecrets,
} from '@shared/utils';
import { catchError, debounceTime, EMPTY, finalize, map, Observable, of, startWith, Subject, switchMap } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { InputNumberComponent } from '../../app-input-number/input-number.component';
import { ValidationErrorsComponent } from '../../app-validation-errors/validation-errors.component';
import { BinnedModelConfigNoteComponent } from '../../binned-model-config-note/binned-model-config-note.component';
import { BinnedSecretNoteComponent } from '../../binned-secret-note/binned-secret-note.component';
import { ButtonComponent } from '../../buttons';
import { DialogShellComponent } from '../../dialog-shell/dialog-shell.component';
import { ErrorBannerComponent } from '../../error-banner/error-banner.component';
import { CustomInputComponent } from '../../form-input/form-input.component';
import { HintMessageComponent } from '../../hint-message/hint-message.component';
import { collectControlIssues, Issue, IssuesPanelComponent, scrollAndFocusControl } from '../../issues-panel';
import { KeyValueListComponent } from '../../key-value-list/key-value-list.component';
import { SchemaFormComponent } from '../../schema-form/schema-form.component';
import { SelectComponent, SelectItem } from '../../select/select.component';

/** The config kinds this dialog creates and edits; each has its own config table. */
export type ModelConfigKind = Extract<ModelKind, 'llm' | 'embedding' | 'decision'>;

/** Creates a config of `kind`, or edits the one with `configId`. */
export interface ModelConfigDialogData {
    kind: ModelConfigKind;
    configId?: number;
}

/** One setting or connection field fitted to the model, as the change list shows it. */
interface ParameterChange {
    name: string;
    text: string;
}

/** What an edited config was loaded with: an unchanged model is saved by its row id. */
interface LoadedConfig {
    modelId: number;
    provider: string | null;
    modelName: string | null;
    isVisible: boolean;
    inputCostPerToken: number | null;
    outputCostPerToken: number | null;
    cacheReadCostPerToken: number | null;
    cacheWriteCostPerToken: number | null;
}

type PriceControlName =
    | 'input_price_per_million'
    | 'output_price_per_million'
    | 'cache_read_price_per_million'
    | 'cache_write_price_per_million';

const KIND_LABELS: Record<ModelConfigKind, string> = {
    llm: 'LLM',
    embedding: 'Embedding',
    decision: 'Decision Model',
};
/** Select options shown by name instead of their raw value. */
const OPTION_LABELS: Record<string, Record<string, string>> = {
    reasoning_effort: REASONING_EFFORT_LABELS,
    reasoning_history: { disabled: 'Off', interleaved: 'Interleaved', preserved: 'Preserved' },
    context_length_exceeded_behavior: { error: 'Fail the request', truncate: 'Shorten the answer' },
};
/** Sample values for connection fields; neutral, as each provider's endpoint differs (a local Ollama is plain http). */
const CONNECTION_PLACEHOLDERS: Record<string, string> = { base_url: 'e.g. https://your-endpoint.example.com' };
/** The base URLs of decision model providers that expect one of their own form. */
const DECISION_BASE_URL_PLACEHOLDERS: Partial<Record<string, string>> = {
    azure_ai: 'https://<resource>.services.ai.azure.com',
    cloudflare: 'https://api.cloudflare.com/client/v4/accounts/<account id>/ai/run',
    databricks: 'https://<workspace>/serving-endpoints',
};
/** The decision model provider that links an LLM config; the catalog marks it with `links_llm_config`. */
const LLM_OPTION = 'llm';
/** The main secret field's text until the catalog names the chosen provider's own. */
const DEFAULT_MAIN_SECRET = {
    label: 'Provider key',
    helpText: 'The stored secret that holds the provider key: the API key from your AI provider',
};
const SCHEMA_LOAD_ERROR = "Failed to load the model's settings.";
const MODEL_SEARCH_DEBOUNCE_MS = 300;
/** The model list's groups once the user has starred one of the provider's models; starred ones are listed twice. */
const FAVORITES_GROUP = 'Favorites';
const ALL_MODELS_GROUP = 'All models';

/** Keys a star the user toggled in this dialog: the same model name may belong to several providers. */
function favoriteKey(provider: string, model: string): string {
    return JSON.stringify([provider, model]);
}

/**
 * Creates or edits an LLM, embedding or decision model config: provider, then model, then the model's Connection and
 * Settings, both rendered from the catalog's schemas. Switching the model keeps the settings the new model takes
 * (clamped to its limits), drops the others and adds its new ones at their defaults, and lists what changed until the
 * save. A stored config is fitted to its own model the same way when it is opened, as a write with a setting the model
 * does not list is refused. Stored connection fields the model does not list are not shown, and go back unchanged with
 * that model. An LLM model can be starred from the model list, which then lists the provider's starred models first,
 * under Favorites, and every model again under All models. A decision model config has no settings, and its LLM option
 * has an LLM config in place of the model and the connection.
 */
@Component({
    selector: 'app-model-config-dialog',
    imports: [
        NgTemplateOutlet,
        ReactiveFormsModule,
        BinnedModelConfigNoteComponent,
        BinnedSecretNoteComponent,
        ButtonComponent,
        CustomInputComponent,
        DialogShellComponent,
        EnterSubmitDirective,
        ErrorBannerComponent,
        HintMessageComponent,
        InputNumberComponent,
        IssuesPanelComponent,
        KeyValueListComponent,
        MatTooltip,
        SchemaFormComponent,
        SelectComponent,
        ValidationErrorsComponent,
    ],
    templateUrl: './model-config-dialog.component.html',
    styleUrls: ['./model-config-dialog.component.scss'],
})
export class ModelConfigDialogComponent implements OnInit {
    private readonly parametersForm = viewChild<SchemaFormComponent>('parametersForm');

    // Ahead of the fields below, which are built from it.
    private readonly data = inject<ModelConfigDialogData>(DIALOG_DATA);
    protected readonly kind = this.data.kind;
    protected readonly configId = this.data.configId;
    protected readonly isEditMode = this.configId !== undefined;
    protected readonly isLlm = this.kind === 'llm';
    protected readonly isDecision = this.kind === 'decision';

    protected readonly form = new FormGroup({
        custom_name: new FormControl('', { nonNullable: true, validators: Validators.required }),
        provider: new FormControl<string | null>(null, Validators.required),
        // Enabled once a provider is chosen.
        model_name: new FormControl<string | null>({ value: null, disabled: true }, Validators.required),
        api_key_secret_id: new FormControl<number | null>(null),
        // Enabled for the decision model's LLM option.
        llm_config: new FormControl<number | null>({ value: null, disabled: true }, Validators.required),
        timeout: new FormControl<number | null>(120, [Validators.min(1), Validators.max(600)]),
        extra_headers: new FormControl<Record<string, string>>({}, { nonNullable: true }),
        pricing: new FormGroup(
            {
                input_price_per_million: new FormControl<number | null>(null, Validators.min(0)),
                output_price_per_million: new FormControl<number | null>(null, Validators.min(0)),
                // Enabled once both the input and the output price are set.
                cache_read_price_per_million: new FormControl<number | null>(
                    { value: null, disabled: true },
                    Validators.min(0)
                ),
                cache_write_price_per_million: new FormControl<number | null>(
                    { value: null, disabled: true },
                    Validators.min(0)
                ),
            },
            { validators: pricePairValidator('input_price_per_million', 'output_price_per_million') }
        ),
    });

    /** An edited config is on its way: the body waits for it. */
    protected readonly isLoading = signal(this.isEditMode);
    protected readonly isSaving = signal(false);
    protected readonly isSchemaLoading = signal(false);
    /** The cache prices wait for both the input and the output price; see `toggleCachePrices`. */
    protected readonly areCachePricesDisabled = signal(true);
    protected readonly errorMessage = signal<string | null>(null);
    /**
     * The server's refusal of the last save, per `parameters.*` / `connection.*` field the form shows; a decision model
     * config's other fields too.
     */
    protected readonly fieldErrors = signal<ConfigFieldError[]>([]);
    protected readonly providers = signal<CatalogProvider[]>([]);
    /** The providers have arrived: an empty list then means the organization offers nothing to pick. */
    protected readonly providersLoaded = signal(false);
    protected readonly catalogModels = signal<CatalogModel[]>([]);
    /** The chosen provider's models, unsearched, have arrived and are none: only a typed name can be picked. */
    protected readonly hasNoListedModels = signal(false);
    protected readonly schemas = signal<ModelSchemas | null>(null);
    protected readonly parameters = signal<Record<string, unknown>>({});
    protected readonly connection = signal<Record<string, unknown>>({});
    /** What fitting the settings to the model changed, on opening a stored config or on a switch; shown until the save. */
    protected readonly changes = signal<ParameterChange[]>([]);
    /** `changes` come from opening the stored config, not from a model switch. */
    protected readonly changesFromStored = signal(false);
    /** The edited config is marked for review. */
    protected readonly needsReview = signal(false);
    protected readonly reviewReasons = signal<string[]>([]);
    /** The edited decision model config as the server has it; null for the other kinds. */
    private readonly storedDecisionConfig = signal<DecisionConfig | null>(null);

    private readonly providerName = toSignal(this.form.controls.provider.valueChanges, { initialValue: null });
    private readonly modelName = toSignal(this.form.controls.model_name.valueChanges, { initialValue: null });
    private readonly llmConfigId = toSignal(this.form.controls.llm_config.valueChanges, { initialValue: null });
    private readonly isFormInvalid = toSignal(
        this.form.statusChanges.pipe(
            startWith(this.form.status),
            map((status) => status === 'INVALID')
        ),
        { requireSync: true }
    );
    /** Secret ids picked in this form: a picked secret in the recycle bin keeps its option. */
    private readonly pickedSecretIds = signal<number[]>([]);
    /**
     * Re-runs the `issues` computation on every form event. Reads from `form.events` rather than
     * `merge(valueChanges, statusChanges)` so that `TouchedChangeEvent` — fired on blur and by
     * `markAllAsTouched()` — also bumps the tick; `valueChanges`/`statusChanges` do not emit for a bare
     * touched flip, which would leave the panel empty while per-field errors already show. A writable
     * counter rather than `toSignal(...)` to avoid the `Object.is` dedupe that drops repeated same-value events.
     */
    private readonly formTick = signal(0);
    protected readonly isIssuesPanelOpen = signal(false);

    protected readonly title = `${this.isEditMode ? 'Edit' : 'Add'} ${KIND_LABELS[this.kind]} Configuration`;
    protected readonly saveLabel = this.isEditMode ? 'Save changes' : 'Create configuration';
    protected readonly providerItems = computed<SelectItem[]>(() => {
        const items: SelectItem[] = this.providers().map((provider) => ({
            name: provider.label,
            value: provider.name,
            tip: provider.recommended ? 'Recommended' : undefined,
        }));
        const current = this.providerName();
        // A config may name its provider by an alias the catalog lists under another name.
        return current && !items.some((item) => item.value === current)
            ? [{ name: current, value: current }, ...items]
            : items;
    });
    /** The stars the user toggled in this dialog; they outrank the `is_favorite` of a list loaded before the toggle. */
    private readonly favoriteToggles = signal<ReadonlyMap<string, boolean>>(new Map());
    /** Stars whose toggle still waits for the server; another click on them is ignored. */
    private readonly pendingFavorites = signal<ReadonlySet<string>>(new Set());
    protected readonly modelItems = computed<SelectItem[]>(() => {
        const models = this.catalogModels();
        const items = models.map((model) => this.modelItem(model, ALL_MODELS_GROUP));
        // LLM models only: the server keeps no stars on embedding models.
        const favorites = this.isLlm
            ? models.filter((model) => this.isFavorite(model)).map((model) => this.modelItem(model, FAVORITES_GROUP))
            : [];
        const current = this.modelName();
        // A search can hide the chosen model, and a hidden custom or a deprecated one is not listed: keep it listed.
        return current && !items.some((item) => item.value === current)
            ? [{ name: current, value: current }, ...favorites, ...items]
            : [...favorites, ...items];
    });
    /** The model list shows a Favorites group first, and so groups its models. */
    protected readonly hasFavoriteModels = computed(() =>
        this.modelItems().some((item) => item.group === FAVORITES_GROUP)
    );
    private readonly selectedProvider = computed(() =>
        this.providers().find((provider) => provider.name === this.providerName())
    );
    protected readonly allowsCustomModel = computed(() => this.selectedProvider()?.custom_models_allowed ?? false);
    protected readonly mainSecretLabel = computed(
        () => this.selectedProvider()?.main_secret_label ?? DEFAULT_MAIN_SECRET.label
    );
    protected readonly mainSecretHelpText = computed(
        () => this.selectedProvider()?.main_secret_help_text ?? DEFAULT_MAIN_SECRET.helpText
    );
    /** The decision model's LLM option is picked. Its name says so until the providers arrive. */
    protected readonly linksLlmConfig = computed(
        () => this.selectedProvider()?.links_llm_config ?? this.providerName() === LLM_OPTION
    );
    protected readonly llmConfigItems = computed<SelectItem[]>(() => [
        ...this.llmConfigStorage.configs().map((config) => ({ name: config.custom_name, value: config.id })),
        ...this.binnedModelConfigs.selectedItems('llm', this.llmConfigId()),
    ]);
    protected readonly hasNoLlmConfigs = computed(
        () => this.llmConfigStorage.isConfigsLoaded() && this.llmConfigStorage.configs().length === 0
    );
    protected readonly hasNoProviders = computed(() => this.providersLoaded() && this.providers().length === 0);
    protected readonly hasConnectionFields = computed(
        () => Object.keys(this.schemas()?.connection.properties ?? {}).length > 0
    );
    protected readonly hasSettings = computed(
        () => Object.keys(this.schemas()?.parameters.properties ?? {}).length > 0
    );
    /**
     * Required connection fields still empty. Only a decision model config waits for them; the server checks the other
     * kinds'.
     */
    private readonly missingConnectionFields = computed<string[]>(() => {
        const required = this.isDecision ? (this.schemas()?.connection.required ?? []) : [];
        return required.filter((name) => !this.connection()[name]);
    });
    protected readonly connectionPlaceholders = computed(() => {
        const baseUrl = this.isDecision && DECISION_BASE_URL_PLACEHOLDERS[this.providerName() ?? ''];
        return baseUrl ? { ...CONNECTION_PLACEHOLDERS, base_url: baseUrl } : CONNECTION_PLACEHOLDERS;
    });
    /** The server's refusals of the form's own fields, by control name. */
    protected readonly controlErrors = computed<Partial<Record<string, string>>>(() =>
        Object.fromEntries(
            this.fieldErrors()
                .filter((error) => !isSettingsError(error))
                .map((error) => [error.field, error.reason])
        )
    );
    /**
     * Only the name differs from the stored decision model config: the server takes it even if a required value is
     * missing. Not for a config without a provider, which must be completed first, nor for a blocked one, which it
     * refuses.
     */
    private readonly isRenameOnly = computed(() => {
        this.formTick();
        const stored = this.storedDecisionConfig();
        if (!stored?.provider || !stored.model_allowed || this.form.controls.custom_name.invalid) return false;
        return deepEqual({ ...stored, ...this.decisionConfigWrite(), custom_name: stored.custom_name }, stored);
    });
    private readonly isIncomplete = computed(
        () =>
            this.isFormInvalid() ||
            !(this.schemas() || this.linksLlmConfig()) ||
            this.missingConnectionFields().length > 0
    );
    protected readonly isSaveDisabled = computed(
        () =>
            this.isSaving() ||
            this.isLoading() ||
            this.isSchemaLoading() ||
            (this.isIncomplete() && !this.isRenameOnly())
    );
    protected readonly secretItems = computed<SelectItem[]>(() =>
        this.secretsStorage.selectItems(this.pickedSecretIds())
    );
    /**
     * The errors stopping a save, and the warnings the user should see before saving, as the issues panel lists them.
     * Form errors are collected without waiting for a touch, so the panel's count reflects what a save attempt would
     * refuse. Each has a `target` that resolves at click time, so a re-render cannot leave a stale reference.
     */
    protected readonly issues = computed<Issue[]>(() => {
        this.formTick();
        const items: Issue[] = [];
        if (this.needsReview() && !this.isOtherModelChosen()) {
            items.push({
                id: 'info:needs-review',
                type: 'info',
                title: 'Configuration needs review',
                message: this.reviewMessage(),
            });
        }
        const changeTitle = this.changesFromStored() ? 'Will change when you save' : 'Changed for the new model';
        for (const change of this.changes()) {
            const [label, detail] = splitChangeText(change.text);
            items.push({
                id: `info:change:${change.name}`,
                type: 'info',
                label,
                title: changeTitle,
                message: detail,
                path: change.name,
            });
        }
        items.push(...collectControlIssues(this.form, CONTROL_LABELS, ERROR_MESSAGES));
        for (const name of this.missingConnectionFields()) {
            items.push({
                id: `error:connection.${name}`,
                type: 'error',
                label: this.schemas()?.connection.properties[name]?.title ?? name,
                title: 'This field is required.',
                path: `connection.${name}`,
            });
        }
        items.push(...this.serverFieldErrorsAsIssues());
        return items;
    });

    /** Why the config needs review and, while its own model is chosen, what to do about the changes listed with it. */
    private readonly reviewMessage = computed(() => {
        const sentences = this.reviewReasons().map((reason) => (reason.endsWith('.') ? reason : `${reason}.`));
        if (sentences.length === 0) sentences.push('Open the dialog and confirm the settings before saving.');
        if (this.changesFromStored() && this.changes().length > 0) {
            const supported = this.schemas()?.parameters.properties ?? {};
            sentences.push(
                this.changes().some((change) => !supported[change.name])
                    ? 'Choose another model to keep the settings listed below, or save to apply the changes.'
                    : 'Check the changes listed below, then save to apply them.'
            );
        }
        return sentences.join(' ');
    });

    protected readonly optionLabels = OPTION_LABELS;
    protected readonly TOKEN_PRICE_HINT = TOKEN_PRICE_HINT;
    protected readonly INPUT_TOKEN_PRICE_HINT = INPUT_TOKEN_PRICE_HINT;
    protected readonly CACHE_PRICES_DISABLED_HINT = 'Set the input and output prices first.';
    protected readonly DEFAULT_STEP_SIZE = DEFAULT_STEP_SIZE;

    private readonly fieldErrorIdPrefix = inject(_IdGenerator).getId('model-config-error-');
    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
    private readonly dialogRef = inject(DialogRef);
    private readonly catalog = inject(ModelCatalogService);
    private readonly llmConfigStorage = inject(LlmConfigStorageService);
    private readonly embeddingConfigStorage = inject(EmbeddingConfigStorageService);
    private readonly decisionConfigStorage = inject(DecisionConfigStorageService);
    private readonly secretsStorage = inject(SecretsStorageService);
    private readonly binnedModelConfigs = inject(BinnedModelConfigsService);
    private readonly toast = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly modelSearches = new Subject<string>();
    private readonly modelQueries = new Subject<{ provider: string; search: string }>();
    /** `initial`: the edited config's own model. Null drops the answer still on its way. */
    private readonly schemaQueries = new Subject<{ provider: string; model: string; initial: boolean } | null>();
    private loaded: LoadedConfig | null = null;
    /** The provider the model list and the connection belong to. */
    private loadedProvider: string | null = null;
    /** The settings of the model before the current one, for the names of the ones a switch drops. */
    private previousProperties: Record<string, JsonSchemaProperty> = {};
    /** Settings no model since took, by name: offered to every model chosen later, never saved. */
    private droppedParameters: Record<string, unknown> = {};
    /** Stored connection fields the config's own model does not list: resent unchanged while that model stays. */
    private undeclaredConnection: Record<string, unknown> = {};
    /** The edited config's model is one the organization does not allow: it opens without it. */
    private isModelBlocked = false;

    constructor() {
        this.form.events.pipe(takeUntilDestroyed()).subscribe(() => this.formTick.update((tick) => tick + 1));
        this.modelSearches.pipe(debounceTime(MODEL_SEARCH_DEBOUNCE_MS), takeUntilDestroyed()).subscribe((search) => {
            if (this.loadedProvider) this.modelQueries.next({ provider: this.loadedProvider, search });
        });
        this.modelQueries
            .pipe(
                switchMap(({ provider, search }) =>
                    this.catalog.models(this.kind, provider, search).pipe(
                        map((models) => ({ models, search })),
                        // A failed load says nothing about which models the provider has.
                        catchError(() => of({ models: [], search: null }))
                    )
                ),
                takeUntilDestroyed()
            )
            .subscribe(({ models, search }) => {
                this.catalogModels.set(models);
                if (search === '') this.hasNoListedModels.set(models.length === 0);
            });
        this.schemaQueries
            .pipe(
                switchMap((query) => {
                    // A new model or provider: the last model's failed load no longer applies. Any other banner (a
                    // refused save, the providers' failed load) stays.
                    if (this.errorMessage() === SCHEMA_LOAD_ERROR) this.errorMessage.set(null);
                    return (query ? this.catalog.schemas(this.kind, query.provider, query.model) : EMPTY).pipe(
                        map((schemas) => ({ schemas, initial: !!query?.initial })),
                        catchError(() => {
                            this.isSchemaLoading.set(false);
                            this.errorMessage.set(SCHEMA_LOAD_ERROR);
                            return EMPTY;
                        })
                    );
                }),
                takeUntilDestroyed()
            )
            .subscribe(({ schemas, initial }) => this.applySchemas(schemas, initial));
        // An edit of one field can fix the refusal of another (a cleared key, the provider's), so any edit drops them all.
        this.form.valueChanges
            .pipe(takeUntilDestroyed())
            .subscribe(() => this.fieldErrors.update((errors) => errors.filter(isSettingsError)));
        this.form.controls.pricing.valueChanges.pipe(takeUntilDestroyed()).subscribe(() => this.toggleCachePrices());
    }

    ngOnInit(): void {
        trackPickedSecrets(this.form, ['api_key_secret_id'], this.pickedSecretIds, this.destroyRef);
        this.secretsStorage
            .getSecrets()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ error: () => this.toast.error('Failed to load secrets.') });
        this.catalog
            .providers(this.kind)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (providers) => {
                    this.providers.set(providers);
                    this.providersLoaded.set(true);
                    this.clearUnlistedProvider();
                },
                error: () => this.errorMessage.set('Failed to load the providers.'),
            });
        if (this.configId !== undefined) this.loadConfig(this.configId);

        this.dialogRef.keydownEvents.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((event) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                event.preventDefault();
                this.onSave();
            }
        });
    }

    /** The id of the server's error under a field, for the field's `aria-describedby`; null while it has none. */
    protected fieldErrorId(field: string): string | null {
        return this.controlErrors()[field] ? `${this.fieldErrorIdPrefix}-${field}` : null;
    }

    protected onProviderChange(): void {
        const provider = this.form.controls.provider.value;
        if (provider === this.loadedProvider) return;
        this.loadedProvider = provider;
        const linksLlmConfig = this.linksLlmConfig();
        this.form.controls.model_name.reset({ value: null, disabled: !provider || linksLlmConfig });
        this.form.controls.llm_config.reset({ value: null, disabled: true });
        this.rememberSettings();
        // A model's schemas still on their way belong to the provider that was left.
        this.schemaQueries.next(null);
        this.isSchemaLoading.set(false);
        this.schemas.set(null);
        // They describe the model that was left; the next one lists its own.
        this.changes.set([]);
        this.connection.set({});
        this.catalogModels.set([]);
        this.hasNoListedModels.set(false);
        if (linksLlmConfig) {
            this.form.controls.api_key_secret_id.setValue(null);
            this.undeclaredConnection = {};
            this.fieldErrors.set([]);
            this.openLlmConfigField();
        } else if (provider) {
            this.modelQueries.next({ provider, search: '' });
        }
    }

    protected onModelSearch(search: string): void {
        this.modelSearches.next(search);
    }

    /** Stars or unstars a model of the list without picking it or closing the list. */
    protected onFavoriteToggle(modelName: unknown): void {
        const provider = this.providerName();
        const model = this.catalogModels().find((item) => item.name === modelName);
        if (!provider || !model) return;
        const key = favoriteKey(provider, model.name);
        if (this.pendingFavorites().has(key)) return;

        const favorite = !this.isFavorite(model);
        this.setFavoriteToggle(key, favorite);
        this.pendingFavorites.update((pending) => new Set(pending).add(key));
        // Not tied to the dialog's lifetime: a dialog closed right after the click would cancel the request, and the
        // star the user saw change would not be saved.
        this.catalog
            .setFavorite(provider, model.name, favorite)
            .pipe(
                finalize(() =>
                    this.pendingFavorites.update((pending) => {
                        const next = new Set(pending);
                        next.delete(key);
                        return next;
                    })
                )
            )
            .subscribe({
                error: (error: HttpErrorResponse) => {
                    this.setFavoriteToggle(key, !favorite);
                    this.toast.error(extractHttpErrorMessage(error, 'Could not update favorite models.'));
                },
            });
    }

    protected onModelChange(): void {
        const provider = this.form.controls.provider.value;
        const model = this.form.controls.model_name.value;
        if (!provider || !model) return;
        this.rememberSettings();
        this.isSchemaLoading.set(true);
        this.schemaQueries.next({ provider, model, initial: false });
    }

    protected onParametersChange(value: Record<string, unknown>): void {
        this.clearEditedErrors('parameters', this.parameters(), value);
        this.parameters.set(value);
    }

    protected onConnectionChange(value: Record<string, unknown>): void {
        this.clearEditedErrors('connection', this.connection(), value);
        this.connection.set(value);
    }

    /** Puts every setting back to the model's default. */
    protected onSetDefaults(): void {
        this.parametersForm()?.resetAll();
    }

    protected onCancel(): void {
        this.dialogRef.close();
    }

    protected toggleIssuesPanel(): void {
        this.isIssuesPanelOpen.update((open) => !open);
    }

    protected closeIssuesPanel(): void {
        this.isIssuesPanelOpen.set(false);
    }

    protected onScrollToIssue(issue: Issue): void {
        if (!issue.path) return;
        const target = this.findControl(issue.path);
        if (!target) return;
        scrollAndFocusControl(target);
    }

    /**
     * The field's control in the DOM, if the form is shown. Looks up the full dotted path first via
     * `[data-field-path]` (nested groups annotate their wrappers with it), then falls back to the schema-form
     * `[data-field]` cell by leaf name, and finally to a `[formcontrolname]` wrapper. Scoped to the dialog
     * host so an overlay (or another open dialog) cannot shadow the match.
     */
    private findControl(path: string): HTMLElement | null {
        const element = this.host.nativeElement;
        const byPath = element.querySelector<HTMLElement>(`[data-field-path="${CSS.escape(path)}"]`);
        if (byPath) return byPath;
        const leaf = path.split('.').pop() ?? path;
        const byDataField = element.querySelector<HTMLElement>(`[data-field="${CSS.escape(leaf)}"]`);
        if (byDataField) return byDataField;
        return element.querySelector<HTMLElement>(`[formcontrolname="${CSS.escape(leaf)}"]`);
    }

    /**
     * Server refusals of `parameters.*` / `connection.*` fields. The friendly name comes from the schema's `title`
     * (the backend ships one per field); the reason is the server's own sentence; `path` carries the full dotted
     * field so the host can locate the schema-form cell.
     */
    private serverFieldErrorsAsIssues(): Issue[] {
        const schemas = this.schemas();
        return this.fieldErrors().map((error) => {
            const [root, name] = splitFieldPath(error.field);
            const property = root && schemas ? schemas[root]?.properties[name] : undefined;
            return {
                id: `error:server:${error.field}`,
                type: 'error',
                label: property?.title ?? CONTROL_LABELS[error.field] ?? name,
                title: error.reason,
                path: error.field,
            };
        });
    }

    protected onSave(): void {
        if (this.isSaveDisabled()) {
            this.form.markAllAsTouched();
            return;
        }
        this.errorMessage.set(null);
        this.isSaving.set(true);
        this.fieldErrors.set([]);
        (this.isDecision ? this.saveDecisionConfig() : this.saveModelConfig())
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => {
                    this.isSaving.set(false);
                    this.toast.success(
                        this.isEditMode ? 'Configuration updated successfully.' : 'Configuration created successfully.'
                    );
                    this.dialogRef.close(true);
                },
                error: (error: HttpErrorResponse) => this.onSaveError(error),
            });
    }

    private loadConfig(configId: number): void {
        this.isLoading.set(true);
        this.configWithModel(configId)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: ({ config, provider, modelName }) => {
                    this.form.patchValue({
                        custom_name: config.custom_name,
                        provider,
                        model_name: modelName,
                        api_key_secret_id: config.api_key_secret_id,
                    });
                    if ('llm_config' in config) {
                        this.form.patchValue({ llm_config: config.llm_config });
                        this.storedDecisionConfig.set(config);
                    } else {
                        this.fillModelConfigFields(config, provider, modelName);
                    }
                    this.connection.set(config.connection);
                    this.needsReview.set(config.needs_review);
                    this.isIssuesPanelOpen.set(config.needs_review);
                    this.reviewReasons.set(config.review_reasons);
                    this.loadedProvider = provider;
                    this.isModelBlocked = !config.model_allowed;
                    this.isLoading.set(false);
                    this.clearUnlistedProvider();
                    // A config whose model is gone has none to look up: the user picks one, as in a new config.
                    if (!provider || !this.form.controls.provider.value) return;
                    if (this.linksLlmConfig()) {
                        this.openLlmConfigField();
                        return;
                    }
                    this.form.controls.model_name.enable();
                    this.modelQueries.next({ provider, search: '' });
                    if (!modelName) return;
                    this.isSchemaLoading.set(true);
                    this.schemaQueries.next({ provider, model: modelName, initial: true });
                },
                // Nothing to edit: a form left open would save blanks over the config.
                error: () => {
                    this.toast.error('Failed to load configuration.');
                    this.dialogRef.close();
                },
            });
    }

    /** The fields a decision model config does not have. */
    private fillModelConfigFields(
        config: GetLlmConfigRequest | EmbeddingConfig,
        provider: string | null,
        modelName: string | null
    ): void {
        this.loaded = {
            modelId: config.model,
            provider,
            modelName,
            isVisible: config.is_visible,
            inputCostPerToken: 'input_cost_per_token' in config ? config.input_cost_per_token : null,
            outputCostPerToken: 'output_cost_per_token' in config ? config.output_cost_per_token : null,
            cacheReadCostPerToken:
                'cache_read_cost_per_token' in config ? (config.cache_read_cost_per_token ?? null) : null,
            cacheWriteCostPerToken:
                'cache_write_cost_per_token' in config ? (config.cache_write_cost_per_token ?? null) : null,
        };
        this.form.patchValue({
            extra_headers: config.extra_headers ?? {},
            timeout: 'timeout' in config ? config.timeout : null,
            pricing: {
                input_price_per_million: perTokenToPerMillion(this.loaded.inputCostPerToken),
                output_price_per_million: perTokenToPerMillion(this.loaded.outputCostPerToken),
                cache_read_price_per_million: perTokenToPerMillion(this.loaded.cacheReadCostPerToken),
                cache_write_price_per_million: perTokenToPerMillion(this.loaded.cacheWriteCostPerToken),
            },
        });
        this.parameters.set(config.parameters);
    }

    /** Offers the LLM configs to link, in place of the model. */
    private openLlmConfigField(): void {
        this.form.controls.llm_config.enable();
        this.binnedModelConfigs.load('llm').pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.llmConfigStorage
            .getAllConfigs()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ error: () => this.toast.error('Failed to load LLM configurations.') });
    }

    /** The config, and the catalog names of its provider and model, which it carries itself (null once it has none). */
    private configWithModel(configId: number): Observable<{
        config: GetLlmConfigRequest | EmbeddingConfig | DecisionConfig;
        provider: string | null;
        modelName: string | null;
    }> {
        const config$ = this.storedConfig(configId);
        // A model the organization does not allow is not offered back: the user picks an allowed one.
        return config$.pipe(
            map((config) => ({
                config,
                // A decision model config an import left without a provider has an empty one.
                provider: config.provider || null,
                modelName: config.model_allowed ? config.model_name : null,
            }))
        );
    }

    private storedConfig(configId: number): Observable<GetLlmConfigRequest | EmbeddingConfig | DecisionConfig> {
        if (this.isLlm) return this.llmConfigStorage.getConfigById(configId);
        if (!this.isDecision) return this.embeddingConfigStorage.getConfigById(configId);
        // Never from the cache: the key and the review reasons also change outside this dialog.
        return this.decisionConfigStorage.getAllConfigs(true).pipe(
            map((configs) => {
                const config = configs.find((candidate) => candidate.id === configId);
                if (!config) throw new Error(`No decision model config ${configId}`);
                return config;
            })
        );
    }

    private applySchemas(schemas: ModelSchemas, initial: boolean): void {
        const current = { ...this.droppedParameters, ...this.parameters() };
        this.droppedParameters = Object.fromEntries(
            Object.entries(current).filter(([name]) => !schemas.parameters.properties[name])
        );
        const fitted = this.hasModel()
            ? fitParameters(current, schemas.parameters, schemas.defaults, this.previousProperties, initial)
            : { parameters: { ...schemas.defaults }, changes: [] };
        const connectionFields = schemas.connection.properties;
        const undeclared = initial
            ? Object.fromEntries(Object.entries(this.connection()).filter(([name]) => !(name in connectionFields)))
            : {};
        // What only the config's own model was sent goes with a switch, and is listed.
        const dropped = initial ? [] : Object.keys(this.undeclaredConnection);
        this.undeclaredConnection = undeclared;
        this.parameters.set(fitted.parameters);
        this.changes.set([
            ...fitted.changes,
            ...dropped.map((name) => ({
                name: `connection.${name}`,
                text: `${name}: connection field removed, the new model does not use it`,
            })),
        ]);
        this.changesFromStored.set(initial);
        this.connection.update((connection) =>
            Object.fromEntries(Object.entries(connection).filter(([name]) => name in connectionFields))
        );
        this.fieldErrors.set([]);
        this.schemas.set(schemas);
        this.isSchemaLoading.set(false);
    }

    /** One option of the model list; an LLM model's carries the star that toggles it as a favorite. */
    private modelItem(model: CatalogModel, group: string): SelectItem {
        const item = {
            name: model.name,
            value: model.name,
            tip: model.custom ? 'Custom' : model.recommended ? 'Recommended' : undefined,
            group,
        };
        if (!this.isLlm) return item;
        const favorite = this.isFavorite(model);
        return {
            ...item,
            trailingActionIcon: favorite ? 'star-filled' : 'star',
            trailingActionLabel: `Favorite ${model.name}`,
            trailingActionPressed: favorite,
            trailingActionTooltip: favorite ? 'Remove from favorites' : 'Add to favorites',
        };
    }

    private isFavorite(model: CatalogModel): boolean {
        const provider = this.providerName();
        const toggled = provider === null ? undefined : this.favoriteToggles().get(favoriteKey(provider, model.name));
        return toggled ?? model.is_favorite;
    }

    private setFavoriteToggle(key: string, favorite: boolean): void {
        this.favoriteToggles.update((toggles) => new Map(toggles).set(key, favorite));
    }

    /**
     * The blocked model's provider, once the providers show the organization no longer offers it, is cleared too: the
     * user picks both again. A provider still listed is kept.
     */
    private clearUnlistedProvider(): void {
        const provider = this.form.controls.provider.value;
        if (!this.isModelBlocked || !this.providersLoaded() || !provider) return;
        if (this.providers().some((listed) => listed.name === provider)) return;
        this.form.controls.provider.setValue(null);
        this.onProviderChange();
    }

    /**
     * The form no longer holds the stored LLM or embedding config's model, which the review reasons of such a config
     * are about, except a missing secret: a saved config that still names one is marked again. Never true for a
     * decision model config: its reasons can be about the key, which a switch keeps.
     */
    private isOtherModelChosen(): boolean {
        const { provider, model_name } = this.form.getRawValue();
        if (!this.loaded || !provider) return false;
        return provider !== this.loaded.provider || (!!model_name && model_name !== this.loaded.modelName);
    }

    /** A model was chosen before: its settings are what a switch keeps. */
    private hasModel(): boolean {
        return Object.keys(this.previousProperties).length > 0 || this.loaded !== null;
    }

    private rememberSettings(): void {
        const properties = this.schemas()?.parameters.properties;
        if (properties) this.previousProperties = { ...this.previousProperties, ...properties };
    }

    /** The edited config's own model goes by its row id; any other by provider and name. */
    private modelReference(provider: string, modelName: string): ConfigModelReference {
        const loaded = this.loaded;
        return loaded && loaded.provider === provider && loaded.modelName === modelName
            ? { model: loaded.modelId }
            : { provider, model_name: modelName };
    }

    private decisionConfigWrite(): DecisionConfigWrite {
        const value = this.form.getRawValue();
        return {
            custom_name: value.custom_name.trim(),
            provider: value.provider!,
            model_name: value.model_name,
            api_key_secret_id: value.api_key_secret_id,
            llm_config: value.llm_config,
            connection: { ...this.undeclaredConnection, ...this.connection() },
        };
    }

    private saveDecisionConfig(): Observable<unknown> {
        const config = this.decisionConfigWrite();
        return this.configId === undefined
            ? this.decisionConfigStorage.createConfig(config)
            : this.decisionConfigStorage.updateConfig(this.configId, config);
    }

    private saveModelConfig(): Observable<unknown> {
        const value = this.form.getRawValue();
        const fields = {
            ...this.modelReference(value.provider!, value.model_name!),
            custom_name: value.custom_name.trim(),
            api_key_secret_id: value.api_key_secret_id,
            extra_headers: value.extra_headers,
            parameters: this.parameters(),
            connection: { ...this.undeclaredConnection, ...this.connection() },
            is_visible: this.loaded?.isVisible ?? true,
        };
        return this.saveRequest(fields, value.timeout, value.pricing);
    }

    private saveRequest(
        fields: CreateEmbeddingConfigRequest,
        timeout: number | null,
        pricing: Record<PriceControlName, number | null>
    ): Observable<unknown> {
        const id = this.configId;
        if (!this.isLlm) {
            return id === undefined
                ? this.embeddingConfigStorage.createConfig(fields)
                : this.embeddingConfigStorage.updateConfig({ ...fields, id });
        }
        const llmFields = {
            ...fields,
            timeout,
            input_cost_per_token: this.priceToSave(
                'input_price_per_million',
                pricing.input_price_per_million,
                this.loaded?.inputCostPerToken
            ),
            output_cost_per_token: this.priceToSave(
                'output_price_per_million',
                pricing.output_price_per_million,
                this.loaded?.outputCostPerToken
            ),
            cache_read_cost_per_token: this.priceToSave(
                'cache_read_price_per_million',
                pricing.cache_read_price_per_million,
                this.loaded?.cacheReadCostPerToken
            ),
            cache_write_cost_per_token: this.priceToSave(
                'cache_write_price_per_million',
                pricing.cache_write_price_per_million,
                this.loaded?.cacheWriteCostPerToken
            ),
        };
        return id === undefined
            ? this.llmConfigStorage.createConfig(llmFields)
            : this.llmConfigStorage.updateConfig({ ...llmFields, id });
    }

    /** An untouched stored price goes back as stored, not through the per-1M conversion. */
    private priceToSave(
        controlName: PriceControlName,
        pricePerMillion: number | null,
        storedPricePerToken: number | null | undefined
    ): number | null {
        const control = this.form.controls.pricing.controls[controlName];
        // A disabled cache price has no base prices to go with: the server refuses one sent alone.
        if (control.disabled) return null;
        if (this.loaded && !control.dirty) return storedPricePerToken ?? null;
        return perMillionToPerToken(pricePerMillion);
    }

    /** The cache prices only refine a custom price, so they wait for both the input and the output price. */
    private toggleCachePrices(): void {
        const pricing = this.form.controls.pricing.controls;
        const hasBasePrices =
            pricing.input_price_per_million.value !== null && pricing.output_price_per_million.value !== null;
        this.areCachePricesDisabled.set(!hasBasePrices);
        for (const control of [pricing.cache_read_price_per_million, pricing.cache_write_price_per_million]) {
            if (hasBasePrices === control.enabled) continue;
            if (hasBasePrices) {
                control.enable({ emitEvent: false });
                continue;
            }
            // Cleared, so the field shows what a save sends (null); dirty, so a re-enabled empty field is not
            // taken as the untouched stored price.
            if (control.value !== null) {
                control.setValue(null, { emitEvent: false });
                control.markAsDirty();
            }
            control.disable({ emitEvent: false });
        }
    }

    private onSaveError(error: HttpErrorResponse): void {
        this.isSaving.set(false);
        const errors = responseFieldErrors(error);
        const shown = errors.filter((item) => this.isShownField(item.field));
        this.fieldErrors.set(shown);
        if (this.isDecision && errors.length > 0) {
            // Only what no field shows: a field's own error would stay in the banner after the field is fixed.
            const others = extractFieldErrors(error).filter(({ attr }) => !attr || !this.isShownField(attr));
            if (others.length > 0) {
                this.errorMessage.set(
                    others.map(({ attr, detail }) => (attr ? `${attr}: ${detail}` : detail)).join(' ')
                );
            }
            return;
        }
        if (errors.some(isSettingsError)) {
            // An error with no field on screen to sit under is said in the banner, never dropped.
            const others = errors.filter((item) => !shown.includes(item));
            if (others.length > 0) {
                this.errorMessage.set(others.map((item) => `${item.field}: ${item.reason}`).join(' '));
            }
            return;
        }
        const fallback = this.isEditMode ? 'Configuration update failed.' : 'Configuration creation failed.';
        if (isClientError(error)) {
            this.errorMessage.set(extractHttpErrorMessage(error, fallback));
            return;
        }
        this.toast.error(fallback);
    }

    /**
     * `field` (`parameters.<name>` or `connection.<name>`) has a control in the form the current schemas render. A
     * decision model config's other fields show their errors too.
     */
    private isShownField(field: string): boolean {
        if (this.isDecision && this.form.get(field)?.enabled) return true;
        const schemas = this.schemas();
        const separator = field.indexOf('.');
        const path = field.slice(0, separator);
        if (!schemas || (path !== 'parameters' && path !== 'connection')) return false;
        return field.slice(separator + 1) in schemas[path].properties;
    }

    /** Drops the server's error of each `path` field whose value the user just changed. */
    private clearEditedErrors(path: string, before: Record<string, unknown>, after: Record<string, unknown>): void {
        if (this.fieldErrors().length === 0) return;
        this.fieldErrors.update((errors) =>
            errors.filter((item) => {
                if (!item.field.startsWith(`${path}.`)) return true;
                const name = item.field.slice(path.length + 1);
                return deepEqual(before[name], after[name]);
            })
        );
    }
}

/** The label the issues panel shows for each form control, matching the field's own `<app-custom-input label="...">`. */
const CONTROL_LABELS: Record<string, string> = {
    custom_name: 'Configuration Name',
    provider: 'Provider',
    model_name: 'Model',
    api_key_secret_id: 'Provider key',
    llm_config: 'LLM configuration',
    timeout: 'Timeout',
    extra_headers: 'Header Configuration',
    input_price_per_million: 'Input price',
    output_price_per_million: 'Output price',
    cache_read_price_per_million: 'Cache read price',
    cache_write_price_per_million: 'Cache write price',
    pricing: 'Pricing',
};

const ERROR_MESSAGES: Record<string, (error: unknown) => string> = {
    pricePair: () => "Set both the input and output price, or leave both empty to use the provider's pricing.",
    keyValueList: () => 'Fill both the name and the value for every row, or remove the row.',
};

/** Splits a server error path like `parameters.temperature` into its root and the field name. */
function splitFieldPath(path: string): ['parameters' | 'connection' | null, string] {
    const separator = path.indexOf('.');
    if (separator < 0) return [null, path];
    const root = path.slice(0, separator);
    const name = path.slice(separator + 1);
    if (root === 'parameters' || root === 'connection') return [root, name];
    return [null, path];
}

/** Splits a change line (`"Frequency penalty: added, set to 0"`) into its field label and the detail. */
function splitChangeText(text: string): [string, string] {
    const separator = text.indexOf(':');
    if (separator < 0) return ['', text];
    return [text.slice(0, separator).trim(), text.slice(separator + 1).trim()];
}

/** The errors of a refused save that name a field, as `field` (its dotted path) and `reason`. */
function responseFieldErrors(error: HttpErrorResponse): ConfigFieldError[] {
    return extractFieldErrors(error).flatMap(({ attr, detail }) => (attr ? [{ field: attr, reason: detail }] : []));
}

/** The error names a setting or a connection field. */
function isSettingsError(item: ConfigFieldError): boolean {
    return item.field.startsWith('parameters.') || item.field.startsWith('connection.');
}

/**
 * The settings fitted to a model (`initial`: the config's own, when the dialog opens): a value it takes is kept (a number clamped
 * to its limits, a choice it does not offer back to its default), one it does not take is dropped, and one of its own
 * that is missing starts at its default.
 */
function fitParameters(
    current: Record<string, unknown>,
    schema: JsonSchema,
    defaults: Record<string, unknown>,
    previousProperties: Record<string, JsonSchemaProperty>,
    initial: boolean
): { parameters: Record<string, unknown>; changes: ParameterChange[] } {
    const parameters: Record<string, unknown> = {};
    const changes: ParameterChange[] = [];
    for (const [name, value] of Object.entries(current)) {
        const property = schema.properties[name];
        if (!property) {
            const previous = previousProperties[name];
            const oldValue = value == null ? null : formatValue(name, value, previous);
            const detail = initial
                ? `${oldValue === null ? '' : `${oldValue} is `}not supported by this model and will be removed when you save`
                : `removed${oldValue === null ? '' : ` (was ${oldValue})`}, the new model does not support it`;
            changes.push({ name, text: `${previous?.title ?? name}: ${detail}` });
            continue;
        }
        const fitted = fitValue(value, property, defaults[name]);
        if (fitted !== null) parameters[name] = fitted;
        if (!deepEqual(fitted, value)) {
            changes.push({
                name,
                text: `${property.title ?? name}: ${formatValue(name, value, property)} → ${formatValue(
                    name,
                    fitted,
                    property
                )}`,
            });
        }
    }
    for (const [name, value] of Object.entries(defaults)) {
        const property = schema.properties[name];
        if (name in current || !property) continue;
        parameters[name] = value;
        changes.push({ name, text: `${property.title ?? name}: added, set to ${formatValue(name, value, property)}` });
    }
    return { parameters, changes };
}

/** `value` within what `property` allows: a number clamped to its limits, an unknown choice replaced by the default. */
function fitValue(value: unknown, property: JsonSchemaProperty, defaultValue: unknown): unknown {
    if (typeof value === 'number') {
        return Math.min(property.maximum ?? Infinity, Math.max(property.minimum ?? -Infinity, value));
    }
    if (property.enum && !property.enum.includes(value as string | null)) return defaultValue ?? null;
    return value;
}

/** `value` as its control shows it: a percent setting in percent, a choice by its display name; plain without a schema. */
function formatValue(name: string, value: unknown, property: JsonSchemaProperty | undefined): string {
    if (value === null || value === undefined) return 'not set';
    if (typeof value === 'number' && property?.['x-widget'] === 'percent') {
        return `${Number((value * (property['x-scale'] ?? 100)).toFixed(2))}%`;
    }
    if (typeof value === 'string') return (property && OPTION_LABELS[name]?.[value]) ?? value;
    return typeof value === 'object' ? JSON.stringify(value) : String(value);
}
