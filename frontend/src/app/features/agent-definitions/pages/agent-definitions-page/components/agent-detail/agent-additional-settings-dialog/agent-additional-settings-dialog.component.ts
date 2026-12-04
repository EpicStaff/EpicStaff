import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormBuilder, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { ButtonComponent, IconButtonComponent, SelectItem, TabButtonComponent } from '@shared/components';
import { DEFAULT_REALTIME_VOICE, DEFAULT_VOICE_BY_PROVIDER, DEFAULT_VOICE_PROVIDER } from '@shared/constants';
import { EnterSubmitDirective } from '@shared/directives';
import { VoiceProvider } from '@shared/models';
import { FullLLMConfigService, RealtimeVoice, RealtimeVoicesService } from '@shared/services';

import { NewVoiceDefaultsService } from '../../../../../../../services/new-voice-defaults.service';
import { ElevenLabsRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/openai-realtime-config-storage.service';
import {
    AdvancedTabComponent,
    ExecutionTabComponent,
    GeneralTabComponent,
    Tab,
    TabId,
    VoiceTabComponent,
} from './tabs';

export interface AgentAdditionalSettingsData {
    fcm_llm_config: number | null;
    openai_config: number | null;
    elevenlabs_config: number | null;
    gemini_config: number | null;
    voice: string | null;
    /** The agent has no voice settings yet: the voice tab opens with the user's voice defaults. */
    newVoiceSettings: boolean;
    max_iter: number;
    max_rpm: number;
    max_execution_time: number;
    max_retry_limit: number;
    cache: boolean;
    max_tool_calls: number;
    tool_timeout: number;
    max_consecutive_failures: number;
    schema_max_retries: number;
}

export interface AgentAdditionalSettingsResult {
    fcm_llm_config: number | null;
    openai_config: number | null;
    elevenlabs_config: number | null;
    gemini_config: number | null;
    voice: string;
    max_iter: number;
    max_rpm: number;
    max_execution_time: number;
    max_retry_limit: number;
    cache: boolean;
    max_tool_calls: number;
    tool_timeout: number;
    max_consecutive_failures: number;
    schema_max_retries: number;
}

@Component({
    selector: 'app-agent-additional-settings-dialog',
    imports: [
        ReactiveFormsModule,
        IconButtonComponent,
        ButtonComponent,
        TabButtonComponent,
        GeneralTabComponent,
        ExecutionTabComponent,
        AdvancedTabComponent,
        VoiceTabComponent,
        EnterSubmitDirective,
    ],
    templateUrl: './agent-additional-settings-dialog.component.html',
    styleUrls: ['./agent-additional-settings-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AgentAdditionalSettingsDialogComponent implements OnInit {
    private readonly fb = inject(FormBuilder);
    private readonly destroyRef = inject(DestroyRef);
    private readonly fullLlmConfigService = inject(FullLLMConfigService);
    private readonly openaiStorage = inject(OpenAIRealtimeConfigStorageService);
    private readonly elevenLabsStorage = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly geminiStorage = inject(GeminiRealtimeConfigStorageService);
    private readonly voicesService = inject(RealtimeVoicesService);
    private readonly voiceDefaults = inject(NewVoiceDefaultsService);
    private readonly data = inject<AgentAdditionalSettingsData>(DIALOG_DATA);

    readonly dialogRef = inject<DialogRef<AgentAdditionalSettingsResult | undefined>>(DialogRef);

    readonly activeTab = signal<TabId>(TabId.GENERAL);
    readonly loadingLLMs = signal<boolean>(true);
    readonly combinedLLMs = this.fullLlmConfigService.fullConfigs;
    readonly voicesMap = signal<Record<string, RealtimeVoice[]>>({});

    readonly tabs: Tab[] = [
        { id: TabId.GENERAL, label: 'General' },
        { id: TabId.VOICE, label: 'Voice' },
        { id: TabId.EXECUTION, label: 'Execution' },
        { id: TabId.ADVANCED, label: 'Advanced' },
    ];

    readonly activeProvider = signal<VoiceProvider | null>(this.initialProvider());

    openaiConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.openaiStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
    ]);
    elevenLabsConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.elevenLabsStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
    ]);
    geminiConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.geminiStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
    ]);

    readonly form: FormGroup = this.fb.group({
        fcm_llm_config: [this.data.fcm_llm_config],
        openai_config: [this.data.openai_config],
        elevenlabs_config: [this.data.elevenlabs_config],
        gemini_config: [this.data.gemini_config],
        voice: [this.initialVoice(), [Validators.maxLength(100)]],
        max_iter: [this.data.max_iter, [Validators.required, Validators.min(1), Validators.max(90)]],
        max_rpm: [this.data.max_rpm, [Validators.required, Validators.min(1), Validators.max(240)]],
        max_execution_time: [
            Math.round(this.data.max_execution_time / 60),
            [Validators.required, Validators.min(1), Validators.max(30)],
        ],
        max_retry_limit: [this.data.max_retry_limit, [Validators.required, Validators.min(0), Validators.max(10)]],
        schema_max_retries: [
            this.data.schema_max_retries,
            [Validators.required, Validators.min(0), Validators.max(20)],
        ],
        max_tool_calls: [this.data.max_tool_calls, [Validators.required, Validators.min(1), Validators.max(300)]],
        tool_timeout: [this.data.tool_timeout, [Validators.required, Validators.min(10), Validators.max(1800)]],
        max_consecutive_failures: [
            this.data.max_consecutive_failures,
            [Validators.required, Validators.min(1), Validators.max(20)],
        ],
        // Cache is not implemented on the backend runtime yet — shown but disabled.
        cache: [{ value: this.data.cache, disabled: true }],
    });

    ngOnInit(): void {
        this.fullLlmConfigService
            .getFullLLMConfigs()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: () => this.loadingLLMs.set(false),
                error: () => this.loadingLLMs.set(false),
            });

        this.voicesService
            .getVoices()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((map) => {
                this.voicesMap.set(map);
            });

        this.openaiStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.elevenLabsStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.geminiStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
    }

    onProviderSelect(provider: VoiceProvider): void {
        this.activeProvider.set(provider);
        if (this.data.newVoiceSettings) {
            this.form.patchValue({ voice: this.newVoiceFor(provider) });
            return;
        }
        // ElevenLabs uses a free-form voice id — clear so the user re-enters it.
        if (provider === 'elevenlabs') this.form.patchValue({ voice: '' });
    }

    save(): void {
        if (this.form.invalid) return;

        const provider = this.activeProvider();
        const v = this.form.getRawValue();
        this.dialogRef.close({
            ...v,
            max_execution_time: this.executionTimeInSeconds(v.max_execution_time),
            voice: v.voice ?? '',
            openai_config: provider === 'openai' ? v.openai_config : null,
            elevenlabs_config: provider === 'elevenlabs' ? v.elevenlabs_config : null,
            gemini_config: provider === 'gemini' ? v.gemini_config : null,
        } as AgentAdditionalSettingsResult);
    }

    // The control shows rounded minutes; an unchanged value must not turn e.g. 90s into 120s.
    private executionTimeInSeconds(minutes: number): number {
        const storedSeconds = this.data.max_execution_time;
        return minutes === Math.round(storedSeconds / 60) ? storedSeconds : minutes * 60;
    }

    /** New voice settings start with the user's provider; existing ones with the provider they have a config of. */
    private initialProvider(): VoiceProvider {
        if (this.data.newVoiceSettings) return this.voiceDefaults.provider() ?? DEFAULT_VOICE_PROVIDER;
        if (this.data.gemini_config != null) return 'gemini';
        if (this.data.elevenlabs_config != null) return 'elevenlabs';
        return 'openai';
    }

    /** Existing voice settings keep their own voice. */
    private initialVoice(): string {
        if (!this.data.newVoiceSettings) return this.data.voice ?? DEFAULT_REALTIME_VOICE;
        return this.newVoiceFor(this.initialProvider());
    }

    /** The voice new voice settings take for `provider`: the user's, else the provider's app default. */
    private newVoiceFor(provider: VoiceProvider): string {
        return this.voiceDefaults.voiceFor(provider) ?? DEFAULT_VOICE_BY_PROVIDER[provider];
    }

    protected readonly TabId = TabId;
}
