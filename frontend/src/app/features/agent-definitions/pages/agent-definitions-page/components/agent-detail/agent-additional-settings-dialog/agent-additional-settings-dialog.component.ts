import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormBuilder, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { ButtonComponent, IconButtonComponent, SelectItem, TabButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { RealtimeVoicesMap, RealtimeVoicesService } from '@shared/services';
import { unofferedVoiceError } from '@shared/utils';

import { ConfigService } from '../../../../../../../services/config';
import { ElevenLabsRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/openai-realtime-config-storage.service';
import {
    AdvancedTabComponent,
    ExecutionTabComponent,
    REALTIME_PROVIDERS,
    RealtimeProvider,
    Tab,
    TabId,
    VoiceTabComponent,
} from './tabs';

export interface AgentAdditionalSettingsData {
    openai_config: number | null;
    elevenlabs_config: number | null;
    gemini_config: number | null;
    voice: string | null;
    max_iter: number;
    max_rpm: number;
    max_execution_time: number;
    max_retry_limit: number;
    prompt_caching_enabled: boolean;
    /** Whether the agent's primary or fallback model takes prompt-cache markers; only then is the Advanced tab shown. */
    promptCachingAvailable: boolean;
    max_tool_calls: number;
    tool_timeout: number;
    max_consecutive_failures: number;
    schema_max_retries: number;
}

export interface AgentAdditionalSettingsResult {
    openai_config: number | null;
    elevenlabs_config: number | null;
    gemini_config: number | null;
    voice: string;
    max_iter: number;
    max_rpm: number;
    max_execution_time: number;
    max_retry_limit: number;
    prompt_caching_enabled: boolean;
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
    private readonly openaiStorage = inject(OpenAIRealtimeConfigStorageService);
    private readonly elevenLabsStorage = inject(ElevenLabsRealtimeConfigStorageService);
    private readonly geminiStorage = inject(GeminiRealtimeConfigStorageService);
    private readonly voicesService = inject(RealtimeVoicesService);
    private readonly data = inject<AgentAdditionalSettingsData>(DIALOG_DATA);
    /** Voice is on (`REALTIME_ENABLED`): otherwise there is no Voice tab and nothing voice-related is loaded. */
    protected readonly isRealtimeEnabled = inject(ConfigService).isRealtimeEnabled;

    readonly dialogRef = inject<DialogRef<AgentAdditionalSettingsResult | undefined>>(DialogRef);

    readonly activeTab = signal<TabId>(this.isRealtimeEnabled ? TabId.VOICE : TabId.EXECUTION);
    /** The voice catalog by provider; null until it loads (and when it cannot be loaded). */
    readonly voicesMap = signal<RealtimeVoicesMap | null>(null);
    /** The voice catalog could not be loaded, so the voice picker has no voices to offer. */
    readonly voicesError = signal(false);
    protected readonly promptCachingAvailable = this.data.promptCachingAvailable;

    readonly tabs: Tab[] = [
        ...(this.isRealtimeEnabled ? [{ id: TabId.VOICE, label: 'Voice' }] : []),
        { id: TabId.EXECUTION, label: 'Execution' },
        // Prompt caching is the tab's only setting.
        ...(this.promptCachingAvailable ? [{ id: TabId.ADVANCED, label: 'Advanced' }] : []),
    ];

    readonly activeProvider = signal<RealtimeProvider | null>(this.initialProvider());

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
        openai_config: [this.data.openai_config],
        elevenlabs_config: [this.data.elevenlabs_config],
        gemini_config: [this.data.gemini_config],
        voice: [this.data.voice ?? '', [Validators.maxLength(100)]],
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
        prompt_caching_enabled: [this.data.prompt_caching_enabled],
    });

    private readonly selectedVoice = toSignal(this.form.controls['voice'].valueChanges, {
        initialValue: this.form.controls['voice'].value,
    });
    /**
     * Why the voice cannot be saved: a stored voice the selected provider does not offer (e.g. a Gemini agent
     * still holding an OpenAI voice), which the server rejects. Save stays disabled while it is set.
     */
    readonly unofferedVoiceMessage = computed<string | null>(() => {
        const provider = this.activeProvider();
        if (!provider || provider === 'elevenlabs') return null;
        const providerName = REALTIME_PROVIDERS.find((item) => item.value === provider)?.name ?? provider;
        return unofferedVoiceError(this.selectedVoice(), providerName, this.voicesMap()?.[provider]);
    });

    ngOnInit(): void {
        if (!this.isRealtimeEnabled) return;

        this.voicesService
            .getVoices()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (map) => this.voicesMap.set(map),
                error: () => this.voicesError.set(true),
            });

        this.openaiStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.elevenLabsStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
        this.geminiStorage.getAllConfigs().pipe(takeUntilDestroyed(this.destroyRef)).subscribe();
    }

    onProviderSelect(provider: RealtimeProvider): void {
        this.activeProvider.set(provider);
        // Back on the provider the agent was saved with: its stored voice returns.
        if (provider === this.initialProvider()) {
            this.form.patchValue({ voice: this.data.voice ?? '' });
            return;
        }
        // A voice id belongs to one provider: keep it only if the new provider offers it, else use its
        // default (""). ElevenLabs has no catalog, so its free-form id always starts empty.
        const voices = provider === 'elevenlabs' ? [] : (this.voicesMap()?.[provider] ?? []);
        const voice: string = this.form.get('voice')?.value ?? '';
        if (!voices.some((candidate) => candidate.id === voice)) this.form.patchValue({ voice: '' });
    }

    save(): void {
        if (this.form.invalid || this.unofferedVoiceMessage()) return;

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

    private initialProvider(): RealtimeProvider {
        if (this.data.gemini_config != null) return 'gemini';
        if (this.data.elevenlabs_config != null) return 'elevenlabs';
        return 'openai';
    }

    protected readonly TabId = TabId;
}
