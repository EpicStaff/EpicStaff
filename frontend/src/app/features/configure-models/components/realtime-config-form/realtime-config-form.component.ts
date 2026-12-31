import { _IdGenerator } from '@angular/cdk/a11y';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    inject,
    input,
    linkedSignal,
    OnInit,
    output,
    signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import {
    BinnedSecretNoteComponent,
    collectControlIssues,
    CustomInputComponent,
    HelpTooltipComponent,
    HintMessageComponent,
    Issue,
    scrollAndFocusControl,
    SelectComponent,
    SelectItem,
    ValidationErrorsComponent,
    WarningNoteComponent,
} from '@shared/components';
import { ElevenLabsRealtimeConfig, GeminiRealtimeConfig, OpenAIRealtimeConfig } from '@shared/models';
import { RealtimeModel, RealtimeModelsMap, RealtimeModelsService, SecretsStorageService } from '@shared/services';
import {
    extractHttpErrorMessage,
    hiddenSecretOf,
    isClientError,
    lockHiddenSecret,
    trackPickedSecrets,
} from '@shared/utils';
import { merge, Observable } from 'rxjs';

import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';

export type RealtimeProvider = 'openai' | 'elevenlabs' | 'gemini';

export type RealtimeConfig = OpenAIRealtimeConfig | ElevenLabsRealtimeConfig | GeminiRealtimeConfig;

const PROVIDERS: { key: RealtimeProvider; label: string }[] = [
    { key: 'openai', label: 'OpenAI' },
    { key: 'elevenlabs', label: 'ElevenLabs' },
    { key: 'gemini', label: 'Gemini' },
];

/** Marks the chosen model in its select's list when the provider does not offer it. */
const UNAVAILABLE_TIP = 'Unavailable';

const REVIEW_TITLE = 'Configuration needs review';

const MODEL_FIELDS = ['model_name', 'transcription_model_name'];

function requiredText(value = ''): FormControl<string> {
    return new FormControl(value, { nonNullable: true, validators: Validators.required });
}

function optionalText(value = ''): FormControl<string> {
    return new FormControl(value, { nonNullable: true });
}

/** The value of an `aria-describedby`; null when nothing describes the field. */
function joinIds(ids: (string | false)[]): string | null {
    return ids.filter(Boolean).join(' ') || null;
}

/**
 * The fields of a voice (realtime) configuration for each provider, and saving them. Used by both the
 * edit dialog and the "Add Configuration" dialog, which own the header and the Cancel / Save buttons.
 */
@Component({
    selector: 'app-realtime-config-form',
    imports: [
        ReactiveFormsModule,
        BinnedSecretNoteComponent,
        CustomInputComponent,
        HelpTooltipComponent,
        HintMessageComponent,
        SelectComponent,
        ValidationErrorsComponent,
        WarningNoteComponent,
    ],
    templateUrl: './realtime-config-form.component.html',
    styleUrls: ['./realtime-config-form.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RealtimeConfigFormComponent implements OnInit {
    /** The config to edit, read once on init; null creates a new one. Editing keeps the provider fixed. */
    readonly config = input<RealtimeConfig | null>(null);
    readonly provider = input<RealtimeProvider>('openai');
    readonly saved = output<void>();

    readonly isSubmitting = signal(false);
    /** Why the last save failed, for the host dialog's error banner; cleared when a save starts. */
    readonly errorMessage = signal<string | null>(null);
    /** Re-runs the `issues` computation on every form event on any of the three provider forms. */
    private readonly formTick = signal(0);
    protected readonly selectedProvider = linkedSignal(() => this.provider());
    protected readonly isEditMode = computed(() => this.config() !== null);
    protected readonly activeForm = computed(() => this.forms[this.selectedProvider()]);
    readonly issues = computed<Issue[]>(() => {
        this.formTick();
        const errors = collectControlIssues(this.activeForm(), CONTROL_LABELS);
        return [
            ...this.reviewIssues(),
            ...(this.isModelNamePending() ? errors.filter(({ path }) => path !== 'model_name') : errors),
        ];
    });
    /** Each chosen model that is not available; the reasons stored with the config while the models are not known. */
    private readonly reviewIssues = computed<Issue[]>(() => {
        if (!this.models()) {
            const reasons = this.storedReviewReasons();
            return reasons.length
                ? [{ id: 'info:needs-review', type: 'info', title: REVIEW_TITLE, message: reasons.join(' ') }]
                : [];
        }
        return [
            ...this.unavailableModelIssues('model_name', 'Voice model', this.modelItems()),
            ...(this.selectedProvider() === 'openai'
                ? this.unavailableModelIssues(
                      'transcription_model_name',
                      'Transcription model',
                      this.transcriptionModelItems()
                  )
                : []),
        ];
    });
    /** The stored reasons, without those naming a model the user has replaced since. */
    private readonly storedReviewReasons = computed<string[]>(() => {
        this.formTick();
        const config = this.config();
        if (!config || this.usesOwnServer()) return [];
        const chosen: Partial<Record<string, unknown>> = this.activeForm().getRawValue();
        const replaced = Object.entries(config)
            .filter(([field, name]) => MODEL_FIELDS.includes(field) && name && name !== chosen[field])
            .map(([, name]) => `'${name}'`);
        return config.review_reasons.filter((reason) => !replaced.some((name) => reason.includes(name)));
    });
    /** The models the server offers; null until they are loaded. */
    private readonly models = signal<RealtimeModelsMap | null>(null);
    protected readonly hasModelsError = signal(false);
    private readonly isLoadingModels = computed(() => !this.models() && !this.hasModelsError());
    /** The name is empty only because the default is still on its way: not the user's mistake yet. */
    protected readonly isModelNamePending = computed(() => {
        this.formTick();
        return this.isLoadingModels() && !this.activeForm().controls.model_name.value;
    });
    protected readonly isTranscriptionModelPending = computed(() => {
        this.formTick();
        // An edited config keeps an empty model, so no default is on its way.
        return this.isLoadingModels() && !this.isEditMode() && !this.openaiForm.controls.transcription_model_name.value;
    });
    protected readonly hasModelNameError = computed(() => {
        this.formTick();
        const control = this.activeForm().controls.model_name;
        return control.invalid && control.touched && !this.isModelNamePending();
    });
    /** The config talks to its own OpenAI-compatible server, which may serve any models. */
    protected readonly usesOwnServer = computed(() => {
        this.formTick();
        return this.selectedProvider() === 'openai' && !!this.openaiForm.controls.base_url.value.trim();
    });
    protected readonly modelItems = computed<SelectItem[]>(() => {
        this.formTick();
        return this.toModelItems(
            this.models()?.[this.selectedProvider()].models,
            this.activeForm().controls.model_name.value
        );
    });
    protected readonly transcriptionModelItems = computed<SelectItem[]>(() => {
        this.formTick();
        return this.toModelItems(
            this.models()?.openai.transcription_models,
            this.openaiForm.controls.transcription_model_name.value
        );
    });
    protected readonly modelNameDescribedBy = computed(() =>
        joinIds([
            this.hasModelsError() && this.noteIds.loadError,
            this.hasUnavailableModel(this.modelItems()) && this.noteIds.modelUnavailable,
            this.hasModelNameError() && this.noteIds.modelNameError,
        ])
    );
    protected readonly transcriptionModelDescribedBy = computed(() =>
        joinIds([
            this.hasModelsError() && this.noteIds.loadError,
            this.hasUnavailableModel(this.transcriptionModelItems()) && this.noteIds.transcriptionModelUnavailable,
        ])
    );
    /**
     * Each secret select's own items: a picked secret in the recycle bin keeps its option in that select only,
     * never offered as a new choice in another.
     */
    protected readonly apiKeyItems = computed<SelectItem[]>(() =>
        this.secretsStorageService.selectItems(this.pickedApiKeyIds[this.selectedProvider()]())
    );
    protected readonly transcriptionKeyItems = computed<SelectItem[]>(() =>
        this.secretsStorageService.selectItems(this.pickedTranscriptionKeyIds())
    );
    /** The edited config's saved secrets the user can't see, by name: the backend keeps each while sent back null. */
    protected readonly hiddenApiKey = computed(() => {
        const config = this.config();
        return hiddenSecretOf(config?.api_key_secret_id, config?.reference_names?.api_key_secret_id);
    });
    protected readonly hiddenTranscriptionKey = computed(() => {
        const config = this.config();
        return config && 'transcription_api_key_secret_id' in config
            ? hiddenSecretOf(
                  config.transcription_api_key_secret_id,
                  config.reference_names?.transcription_api_key_secret_id
              )
            : null;
    });

    protected readonly providers = PROVIDERS;
    private readonly idGenerator = inject(_IdGenerator);
    /** Ids of the notes under the model selects, which the selects are described by. */
    protected readonly noteIds = {
        loadError: this.idGenerator.getId('realtime-models-load-error-'),
        modelUnavailable: this.idGenerator.getId('realtime-model-unavailable-'),
        modelNameError: this.idGenerator.getId('realtime-model-name-error-'),
        transcriptionModelUnavailable: this.idGenerator.getId('realtime-transcription-model-unavailable-'),
    };
    protected readonly openaiForm = new FormGroup({
        custom_name: requiredText(),
        api_key_secret_id: new FormControl<number | null>(null),
        model_name: requiredText(),
        base_url: optionalText(),
        // Null: the voice service's default model.
        transcription_model_name: new FormControl<string | null>(null),
        transcription_api_key_secret_id: new FormControl<number | null>(null),
        voice_recognition_prompt: optionalText(),
    });
    protected readonly elevenLabsForm = new FormGroup({
        custom_name: requiredText(),
        api_key_secret_id: new FormControl<number | null>(null),
        model_name: requiredText(),
        language: optionalText(),
    });
    protected readonly geminiForm = new FormGroup({
        custom_name: requiredText(),
        api_key_secret_id: new FormControl<number | null>(null),
        model_name: requiredText(),
        voice_recognition_prompt: optionalText(),
    });

    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
    private readonly openaiStorage = inject(OpenAIRealtimeConfigStorageService);
    private readonly elevenLabsStorage = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly geminiStorage = inject(GeminiRealtimeConfigStorageService);
    private readonly secretsStorageService = inject(SecretsStorageService);
    private readonly modelsService = inject(RealtimeModelsService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly forms = {
        openai: this.openaiForm,
        elevenlabs: this.elevenLabsForm,
        gemini: this.geminiForm,
    };
    private readonly pickedApiKeyIds = {
        openai: signal<number[]>([]),
        elevenlabs: signal<number[]>([]),
        gemini: signal<number[]>([]),
    };
    private readonly pickedTranscriptionKeyIds = signal<number[]>([]);

    constructor() {
        // All three forms exist for the component's lifetime; subscribe once per form, but only bump the tick
        // for events on the currently-active form so `issues` recomputes when the user sees the change, and
        // emissions from the two inactive forms are ignored.
        for (const form of [this.openaiForm, this.elevenLabsForm, this.geminiForm]) {
            // A form already touched emits nothing when one more of its fields is, so the model field is heard too.
            merge(form.events, form.controls.model_name.events)
                .pipe(takeUntilDestroyed())
                .subscribe(() => {
                    if (form === this.activeForm()) this.formTick.update((tick) => tick + 1);
                });
        }
    }

    ngOnInit(): void {
        const config = this.config();
        if (config) {
            // A null field keeps the form's empty value. Typed as a plain FormGroup:
            // the config carries extra fields (id, authorship) that patchValue ignores but the typed form rejects.
            const form: FormGroup = this.activeForm();
            form.patchValue(Object.fromEntries(Object.entries(config).filter(([, value]) => value !== null)));
            lockHiddenSecret(this.activeForm().controls.api_key_secret_id, this.hiddenApiKey());
            lockHiddenSecret(this.openaiForm.controls.transcription_api_key_secret_id, this.hiddenTranscriptionKey());
        }

        for (const provider of PROVIDERS) {
            trackPickedSecrets(
                this.forms[provider.key],
                ['api_key_secret_id'],
                this.pickedApiKeyIds[provider.key],
                this.destroyRef
            );
        }
        trackPickedSecrets(
            this.openaiForm,
            ['transcription_api_key_secret_id'],
            this.pickedTranscriptionKeyIds,
            this.destroyRef
        );

        this.secretsStorageService
            .getSecrets()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({ error: () => {} });

        this.modelsService
            .getModels()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (models) => {
                    this.models.set(models);
                    this.fillEmptyModels(models);
                },
                error: () => this.hasModelsError.set(true),
            });
    }

    /** Validates the active provider's form and creates or updates the config; emits `saved` on success. */
    submit(): void {
        if (this.isSubmitting()) return;
        const form = this.activeForm();
        if (form.invalid) {
            form.markAllAsTouched();
            return;
        }

        this.isSubmitting.set(true);
        this.errorMessage.set(null);
        this.save()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => {
                    this.isSubmitting.set(false);
                    this.saved.emit();
                },
                error: (error: HttpErrorResponse) => {
                    this.isSubmitting.set(false);
                    // A refusal (4xx) says what to fix, e.g. a missing Secrets "Use" permission; a server error does not.
                    const fallback = 'Failed to save configuration.';
                    this.errorMessage.set(isClientError(error) ? extractHttpErrorMessage(error, fallback) : fallback);
                },
            });
    }

    /** Scrolls the control behind `issue` into view and focuses it, as the issues panel asks. */
    scrollToIssue(issue: Issue): void {
        if (!issue.path) return;
        const target = this.findControl(issue.path);
        if (!target) return;
        scrollAndFocusControl(target);
    }

    /** The field's control in the DOM: by dotted path on `[data-field-path]`, else by `[formcontrolname]` leaf. */
    private findControl(path: string): HTMLElement | null {
        const element = this.host.nativeElement;
        const byPath = element.querySelector<HTMLElement>(`[data-field-path="${CSS.escape(path)}"]`);
        if (byPath) return byPath;
        const leaf = path.split('.').pop() ?? path;
        return element.querySelector<HTMLElement>(`[formcontrolname="${CSS.escape(leaf)}"]`);
    }

    protected selectProvider(provider: RealtimeProvider): void {
        if (this.isEditMode()) return;
        this.selectedProvider.set(provider);
        this.errorMessage.set(null);
    }

    protected hasUnavailableModel(items: SelectItem[]): boolean {
        return items.some(({ tip }) => tip === UNAVAILABLE_TIP);
    }

    /** The issue of the field at `path` when its chosen model is not available, worded as the server's review reason. */
    private unavailableModelIssues(path: string, kind: string, items: SelectItem[]): Issue[] {
        return items
            .filter(({ tip }) => tip === UNAVAILABLE_TIP)
            .map(({ name }) => ({
                id: `info:needs-review:${path}`,
                type: 'info',
                label: CONTROL_LABELS[path],
                title: REVIEW_TITLE,
                message: `${kind} '${name}' is not available.`,
                path,
            }));
    }

    /** Chooses the server's defaults where no model is chosen yet; an edited config may have no transcription model. */
    private fillEmptyModels(models: RealtimeModelsMap): void {
        const defaults: [FormControl<string> | FormControl<string | null>, string | null][] = [
            [this.openaiForm.controls.model_name, models.openai.default_model],
            [this.elevenLabsForm.controls.model_name, models.elevenlabs.default_model],
            [this.geminiForm.controls.model_name, models.gemini.default_model],
        ];
        if (!this.isEditMode()) {
            defaults.push([
                this.openaiForm.controls.transcription_model_name,
                models.openai.default_transcription_model,
            ]);
        }
        for (const [control, defaultModel] of defaults) {
            if (!control.value && defaultModel) control.setValue(defaultModel);
        }
    }

    /** The offered models, and before them the chosen one when it is not offered, so that the select still shows it. */
    private toModelItems(offered: RealtimeModel[] | undefined, chosen: string | null): SelectItem[] {
        const items = (offered ?? []).map(({ name }) => ({ name, value: name }));
        if (!chosen || items.some(({ value }) => value === chosen)) return items;
        // Nothing is known about the model until the list is loaded, or when its server is the config's own.
        const isUnavailable = offered !== undefined && !this.usesOwnServer();
        return [{ name: chosen, value: chosen, tip: isUnavailable ? UNAVAILABLE_TIP : undefined }, ...items];
    }

    private save(): Observable<unknown> {
        const id = this.config()?.id;
        switch (this.selectedProvider()) {
            case 'openai': {
                const form = this.openaiForm.getRawValue();
                // The server refuses an empty name; null means the voice service's default model.
                const value = { ...form, transcription_model_name: form.transcription_model_name || null };
                return id === undefined
                    ? this.openaiStorage.createConfig(value)
                    : this.openaiStorage.updateConfig({ ...value, id });
            }
            case 'elevenlabs': {
                const value = this.elevenLabsForm.getRawValue();
                return id === undefined
                    ? this.elevenLabsStorage.createConfig(value)
                    : this.elevenLabsStorage.updateConfig({ ...value, id });
            }
            case 'gemini': {
                const value = this.geminiForm.getRawValue();
                return id === undefined
                    ? this.geminiStorage.createConfig(value)
                    : this.geminiStorage.updateConfig({ ...value, id });
            }
        }
    }
}

/** The label the issues panel shows for each form control, matching each field's own `<app-custom-input label="...">`. */
const CONTROL_LABELS: Record<string, string> = {
    custom_name: 'Configuration Name',
    api_key_secret_id: 'API Key',
    model_name: 'Model Name',
    base_url: 'Base URL',
    transcription_model_name: 'Transcription Model',
    transcription_api_key_secret_id: 'Transcription API Key',
    voice_recognition_prompt: 'Voice Recognition Prompt',
    language: 'Language',
};
