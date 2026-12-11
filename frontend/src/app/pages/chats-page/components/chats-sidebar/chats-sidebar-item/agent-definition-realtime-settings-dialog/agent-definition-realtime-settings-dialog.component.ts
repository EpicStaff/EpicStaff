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
import { AVAILABLE_LANGUAGES, AVAILABLE_VOICES } from '@shared/constants';
import { EnterSubmitDirective } from '@shared/directives';
import { extractHttpErrorMessage } from '@shared/utils';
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

    settingsForm = signal<FormGroup | null>(null);
    submitting = signal(false);
    errorMessage = signal<string | null>(null);

    readonly activeProvider = signal<RealtimeProvider | null>(null);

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
    voices = AVAILABLE_VOICES;

    readonly providers: SelectItem<RealtimeProvider>[] = [
        { value: 'openai', name: 'OpenAI' },
        { value: 'elevenlabs', name: 'ElevenLabs' },
        { value: 'gemini', name: 'Gemini' },
    ];

    ngOnInit(): void {
        const rt = this.data.realtime;

        if (rt.openai_config != null) this.activeProvider.set('openai');
        else if (rt.elevenlabs_config != null) this.activeProvider.set('elevenlabs');
        else if (rt.gemini_config != null) this.activeProvider.set('gemini');
        else this.activeProvider.set('openai');

        this.settingsForm.set(
            this.fb.group({
                voice: [rt.voice, [Validators.maxLength(100)]],
                wakeword: [rt.wake_word, [Validators.maxLength(255)]],
                stopword: [rt.stop_prompt, [Validators.maxLength(255)]],
                preferredLanguage: [rt.language],
                voice_recognition_prompt: [rt.voice_recognition_prompt],
                openai_config: [rt.openai_config],
                elevenlabs_config: [rt.elevenlabs_config],
                gemini_config: [rt.gemini_config],
            })
        );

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
        if (provider === 'elevenlabs') this.settingsForm()?.patchValue({ voice: '' });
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
        if (!form || form.invalid) return;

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
}
