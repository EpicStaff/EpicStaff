import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormBuilder, FormGroup, FormsModule, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import {
    HelpTooltipComponent,
    RadioButtonComponent,
    SelectComponent,
    SelectItem,
    VoiceSelectorComponent,
} from '@shared/components';
import { AVAILABLE_LANGUAGES } from '@shared/constants';
import { EnterSubmitDirective } from '@shared/directives';
import { RealtimeVoice, RealtimeVoicesMap, RealtimeVoicesService } from '@shared/services';
import { extractHttpErrorMessage, unofferedVoiceError } from '@shared/utils';
import { finalize } from 'rxjs';

import {
    PartialUpdateRealtimeAgentDefinitionRequest,
    RealtimeAgentDefinition,
} from '../../../../../../features/agent-definitions/models/realtime-agent-definition.model';
import { RealtimeAgentDefinitionsApiService } from '../../../../../../features/agent-definitions/services/realtime-agent-definitions-api.service';
import { ElevenLabsRealtimeConfigStorageService } from '../../../../../../features/configure-models/services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../../../../../features/configure-models/services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../../../../../features/configure-models/services/llms/openai-realtime-config-storage.service';
import { ToastService } from '../../../../../../services/notifications';
import { LanguageSelectorComponent } from '../realtime-selectors/language-selector/language-selector.component';

export type RealtimeProvider = 'openai' | 'elevenlabs' | 'gemini';

export interface AgentDefinitionRealtimeSettingsDialogData {
    definitionId: number;
    definitionName: string;
    realtime: RealtimeAgentDefinition;
}

@Component({
    selector: 'app-agent-definition-realtime-settings-dialog',
    imports: [
        MatTooltip,
        EnterSubmitDirective,
        FormsModule,
        HelpTooltipComponent,
        LanguageSelectorComponent,
        RadioButtonComponent,
        ReactiveFormsModule,
        SelectComponent,
        VoiceSelectorComponent,
    ],
    templateUrl: './agent-definition-realtime-settings-dialog.component.html',
    changeDetection: ChangeDetectionStrategy.Eager,
    styleUrls: ['./agent-definition-realtime-settings-dialog.component.scss'],
})
export class AgentDefinitionRealtimeSettingsDialogComponent implements OnInit {
    private readonly dialogRef = inject<DialogRef<RealtimeAgentDefinition>>(DialogRef);
    public readonly data = inject<AgentDefinitionRealtimeSettingsDialogData>(DIALOG_DATA);
    private readonly realtimeApi = inject(RealtimeAgentDefinitionsApiService);
    private readonly fb = inject(FormBuilder);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly openaiStorage = inject(OpenAIRealtimeConfigStorageService);
    private readonly elevenLabsStorage = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly geminiStorage = inject(GeminiRealtimeConfigStorageService);
    private readonly voicesService = inject(RealtimeVoicesService);

    settingsForm = signal<FormGroup | null>(null);
    submitting = signal(false);
    errorMessage = signal<string | null>(null);

    readonly activeProvider = signal<RealtimeProvider | null>(null);
    /** The voice catalog by provider; null until it loads (and when it cannot be loaded). */
    private readonly voicesMap = signal<RealtimeVoicesMap | null>(null);
    /** The voice catalog could not be loaded, so the picker has no voices to offer. */
    readonly voicesError = signal(false);
    /** The form's voice, as a signal for the checks below. */
    private readonly selectedVoice = signal('');
    /** The selected provider's voices from the server catalog; ElevenLabs has none (free-form voice id). */
    readonly availableVoices = computed<RealtimeVoice[]>(() => {
        const provider = this.activeProvider();
        return provider ? (this.voicesMap()?.[provider] ?? []) : [];
    });
    /**
     * Why the voice cannot be saved: a stored voice the selected provider does not offer (e.g. a Gemini agent
     * still holding an OpenAI voice), which the server rejects. Save stays disabled while it is set.
     */
    readonly unofferedVoiceMessage = computed<string | null>(() => {
        const provider = this.activeProvider();
        if (!provider || provider === 'elevenlabs') return null;
        const providerName = this.providers.find((item) => item.value === provider)?.name ?? provider;
        return unofferedVoiceError(this.selectedVoice(), providerName, this.voicesMap()?.[provider]);
    });

    readonly openaiConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.openaiStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
    ]);
    readonly elevenLabsConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.elevenLabsStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
    ]);
    readonly geminiConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.geminiStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
    ]);

    readonly isElevenLabs = computed(() => this.activeProvider() === 'elevenlabs');
    // Only OpenAI has the transcription path that listens for a wake word; the others never use these fields.
    readonly supportsWakeWord = computed(() => this.activeProvider() === 'openai');

    languages = AVAILABLE_LANGUAGES;

    readonly providers: SelectItem<RealtimeProvider>[] = [
        { value: 'openai', name: 'OpenAI' },
        { value: 'elevenlabs', name: 'ElevenLabs' },
        { value: 'gemini', name: 'Gemini' },
    ];

    ngOnInit(): void {
        const rt = this.data.realtime;

        this.activeProvider.set(this.storedProvider());

        const form = this.fb.group({
            voice: [rt.voice, [Validators.maxLength(100)]],
            wakeword: [rt.wake_word, [Validators.maxLength(255)]],
            stopword: [rt.stop_prompt, [Validators.maxLength(255)]],
            preferredLanguage: [rt.language],
            voice_recognition_prompt: [rt.voice_recognition_prompt],
            openai_config: [rt.openai_config],
            elevenlabs_config: [rt.elevenlabs_config],
            gemini_config: [rt.gemini_config],
        });
        this.settingsForm.set(form);

        this.selectedVoice.set(rt.voice);
        form.controls['voice'].valueChanges
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((voice: string | null) => this.selectedVoice.set(voice ?? ''));

        this.voicesService
            .getVoices()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (voices) => this.voicesMap.set(voices),
                error: () => this.voicesError.set(true),
            });

        this.openaiStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.elevenLabsStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.geminiStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();

        this.dialogRef.keydownEvents.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((event: KeyboardEvent) => {
            if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
                event.preventDefault();
                this.onConfirm();
            }
        });
    }

    onProviderSelect(provider: unknown): void {
        this.activeProvider.set(provider as RealtimeProvider);
        // Back on the provider the definition was saved with: its stored voice returns.
        if (provider === this.storedProvider()) {
            this.settingsForm()?.patchValue({ voice: this.data.realtime.voice });
            return;
        }
        // A voice id belongs to one provider: keep it only if the new provider offers it, else use its default ("").
        const voice: string = this.settingsForm()?.get('voice')?.value ?? '';
        if (!this.availableVoices().some((candidate) => candidate.id === voice)) {
            this.settingsForm()?.patchValue({ voice: '' });
        }
    }

    onLanguageChange(langId: string | null): void {
        this.settingsForm()?.patchValue({ preferredLanguage: langId });
    }

    onVoiceChange(voiceId: string): void {
        this.settingsForm()?.patchValue({ voice: voiceId });
    }

    onCancel(): void {
        this.dialogRef.close();
    }

    onConfirm(): void {
        if (this.submitting()) return;

        const form = this.settingsForm();
        if (!form || form.invalid || this.unofferedVoiceMessage()) return;

        this.submitting.set(true);
        this.errorMessage.set(null);

        const v = form.value;
        const provider = this.activeProvider();
        // Hidden wake and stop words stay out of the PATCH, so switching provider keeps their stored values.
        const wakeWordFields: PartialUpdateRealtimeAgentDefinitionRequest = this.supportsWakeWord()
            ? { wake_word: v.wakeword, stop_prompt: v.stopword }
            : {};
        const body: PartialUpdateRealtimeAgentDefinitionRequest = {
            voice: v.voice,
            ...wakeWordFields,
            language: v.preferredLanguage || null,
            voice_recognition_prompt: v.voice_recognition_prompt,
            openai_config: provider === 'openai' ? v.openai_config : null,
            elevenlabs_config: provider === 'elevenlabs' ? v.elevenlabs_config : null,
            gemini_config: provider === 'gemini' ? v.gemini_config : null,
        };

        this.realtimeApi
            .partialUpdate(this.data.definitionId, body)
            .pipe(finalize(() => this.submitting.set(false)))
            .subscribe({
                next: (updated) => {
                    this.toastService.success('Realtime settings updated successfully');
                    this.dialogRef.close(updated);
                },
                error: (error: HttpErrorResponse) => {
                    const fallback = 'Failed to update settings. Please try again.';
                    const isClientError = error.status >= 400 && error.status < 500;
                    const message = isClientError ? extractHttpErrorMessage(error, fallback) : fallback;
                    this.errorMessage.set(message);
                    this.toastService.error(message);
                },
            });
    }

    /** The provider the definition was saved with: the one whose config is set, else OpenAI. */
    private storedProvider(): RealtimeProvider {
        const { realtime } = this.data;
        if (realtime.openai_config != null) return 'openai';
        if (realtime.elevenlabs_config != null) return 'elevenlabs';
        if (realtime.gemini_config != null) return 'gemini';
        return 'openai';
    }
}
