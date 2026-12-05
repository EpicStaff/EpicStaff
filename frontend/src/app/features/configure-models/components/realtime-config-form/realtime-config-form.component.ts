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
} from '@shared/components';
import { ElevenLabsRealtimeConfig, GeminiRealtimeConfig, OpenAIRealtimeConfig } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import {
    extractHttpErrorMessage,
    hiddenSecretOf,
    isClientError,
    lockHiddenSecret,
    trackPickedSecrets,
} from '@shared/utils';
import { Observable } from 'rxjs';

import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';

export type RealtimeProvider = 'openai' | 'elevenlabs' | 'gemini';

export type RealtimeConfig = OpenAIRealtimeConfig | ElevenLabsRealtimeConfig | GeminiRealtimeConfig;

const PROVIDERS: { key: RealtimeProvider; label: string; defaultModel: string }[] = [
    { key: 'openai', label: 'OpenAI', defaultModel: 'gpt-realtime-1.5' },
    { key: 'elevenlabs', label: 'ElevenLabs', defaultModel: 'eleven_turbo_v2_5' },
    { key: 'gemini', label: 'Gemini', defaultModel: 'gemini-3.1-flash-live-preview' },
];

function defaultModel(provider: RealtimeProvider): string {
    return PROVIDERS.find((entry) => entry.key === provider)!.defaultModel;
}

function requiredText(value: string): FormControl<string> {
    return new FormControl(value, { nonNullable: true, validators: Validators.required });
}

function optionalText(value = ''): FormControl<string> {
    return new FormControl(value, { nonNullable: true });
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
        return collectControlIssues(this.activeForm(), CONTROL_LABELS);
    });
    protected readonly modelPlaceholder = computed(() => defaultModel(this.selectedProvider()));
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
    protected readonly openaiForm = new FormGroup({
        custom_name: requiredText(''),
        api_key_secret_id: new FormControl<number | null>(null),
        model_name: requiredText(defaultModel('openai')),
        base_url: optionalText(),
        transcription_model_name: optionalText('whisper-1'),
        transcription_api_key_secret_id: new FormControl<number | null>(null),
        voice_recognition_prompt: optionalText(),
    });
    protected readonly elevenLabsForm = new FormGroup({
        custom_name: requiredText(''),
        api_key_secret_id: new FormControl<number | null>(null),
        model_name: requiredText(defaultModel('elevenlabs')),
        language: optionalText(),
    });
    protected readonly geminiForm = new FormGroup({
        custom_name: requiredText(''),
        api_key_secret_id: new FormControl<number | null>(null),
        model_name: requiredText(defaultModel('gemini')),
        voice_recognition_prompt: optionalText(),
    });

    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
    private readonly openaiStorage = inject(OpenAIRealtimeConfigStorageService);
    private readonly elevenLabsStorage = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly geminiStorage = inject(GeminiRealtimeConfigStorageService);
    private readonly secretsStorageService = inject(SecretsStorageService);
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
            form.events.pipe(takeUntilDestroyed()).subscribe(() => {
                if (form === this.activeForm()) this.formTick.update((tick) => tick + 1);
            });
        }
    }

    ngOnInit(): void {
        const config = this.config();
        if (config) {
            // A null field keeps the form's default, as a new config would get. Typed as a plain FormGroup:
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

    private save(): Observable<unknown> {
        const id = this.config()?.id;
        switch (this.selectedProvider()) {
            case 'openai': {
                const value = this.openaiForm.getRawValue();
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
    model_name: 'Model',
    base_url: 'Base URL',
    transcription_model_name: 'Transcription Model',
    transcription_api_key_secret_id: 'Transcription API Key',
    voice_recognition_prompt: 'Voice Recognition Prompt',
    language: 'Language',
};
