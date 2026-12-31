import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormBuilder, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { ButtonComponent, DialogShellComponent, SelectItem, TabButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { BinnedModelConfigsService, RealtimeVoicesMap, RealtimeVoicesService } from '@shared/services';
import { map } from 'rxjs';

import { ConfigService } from '../../../../../../../services/config';
import { ElevenLabsRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../../../../../configure-models/services/llms/openai-realtime-config-storage.service';
import {
    activeRealtimeProvider,
    REALTIME_PROVIDERS,
    RealtimeProvider,
    unofferedVoiceError,
    voiceAfterProviderSwitch,
} from '../../../../../utils/realtime-provider.util';
import { ExecutionTabComponent, Tab, TabId, VoiceTabComponent } from './tabs';

export interface AgentAdditionalSettingsData {
    openai_config: number | null;
    elevenlabs_config: number | null;
    gemini_config: number | null;
    voice: string | null;
    max_iter: number;
    max_rpm: number;
    max_execution_time: number;
    max_retry_limit: number;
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
    max_tool_calls: number;
    tool_timeout: number;
    max_consecutive_failures: number;
    schema_max_retries: number;
}

type VoiceSettings = Pick<
    AgentAdditionalSettingsResult,
    'openai_config' | 'elevenlabs_config' | 'gemini_config' | 'voice'
>;
type VoiceFormValue = Pick<
    AgentAdditionalSettingsData,
    'openai_config' | 'elevenlabs_config' | 'gemini_config' | 'voice'
>;

@Component({
    selector: 'app-agent-additional-settings-dialog',
    imports: [
        ReactiveFormsModule,
        DialogShellComponent,
        ButtonComponent,
        TabButtonComponent,
        ExecutionTabComponent,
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
    private readonly binnedModelConfigs = inject(BinnedModelConfigsService);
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

    readonly tabs: Tab[] = [
        ...(this.isRealtimeEnabled ? [{ id: TabId.VOICE, label: 'Voice' }] : []),
        { id: TabId.EXECUTION, label: 'Execution' },
    ];

    readonly activeProvider = signal<RealtimeProvider | null>(this.initialProvider());

    openaiConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.openaiStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
        ...this.binnedModelConfigs.selectedItems('openai', this.formValue().openai_config),
    ]);
    elevenLabsConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.elevenLabsStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
        ...this.binnedModelConfigs.selectedItems('elevenlabs', this.formValue().elevenlabs_config),
    ]);
    geminiConfigItems = computed<SelectItem[]>(() => [
        { name: '— None —', value: null },
        ...this.geminiStorage.configs().map((c) => ({ name: c.custom_name, value: c.id })),
        ...this.binnedModelConfigs.selectedItems('gemini', this.formValue().gemini_config),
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
    });

    private readonly formValue = toSignal(this.form.valueChanges.pipe(map(() => this.voiceFormValue())), {
        initialValue: this.voiceFormValue(),
    });
    /**
     * Why the voice cannot be saved: a voice the selected provider does not offer (e.g. a Gemini agent still
     * holding an OpenAI voice), which the server rejects. It blocks Save only through `saveBlockedByVoice`.
     */
    readonly unofferedVoiceMessage = computed<string | null>(() =>
        unofferedVoiceError(this.activeProvider(), this.formValue().voice, this.voicesMap())
    );
    /**
     * The save would change the voice or a provider config, so the voice settings are sent to the server, which
     * then checks the voice. Unchanged settings are not sent (see the agent detail's realtime save).
     */
    readonly voiceSettingsChanged = computed<boolean>(() => {
        const next = this.voiceSettingsToSave(this.activeProvider(), this.formValue());
        return (
            next.openai_config !== (this.data.openai_config ?? null) ||
            next.elevenlabs_config !== (this.data.elevenlabs_config ?? null) ||
            next.gemini_config !== (this.data.gemini_config ?? null) ||
            next.voice !== (this.data.voice ?? '')
        );
    });
    /**
     * Save is blocked only when the server would reject the voice: it is not offered and the save sends it.
     * An untouched unoffered voice stays saveable, as the server accepts it, and the Voice tab shows a warning.
     */
    readonly saveBlockedByVoice = computed<boolean>(
        () => this.unofferedVoiceMessage() !== null && this.voiceSettingsChanged()
    );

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
        REALTIME_PROVIDERS.forEach(({ value }) =>
            this.binnedModelConfigs.load(value).pipe(takeUntilDestroyed(this.destroyRef)).subscribe()
        );
    }

    onProviderSelect(provider: RealtimeProvider): void {
        this.activeProvider.set(provider);
        const currentVoice: string = this.form.get('voice')?.value ?? '';
        const voice = voiceAfterProviderSwitch(provider, {
            currentVoice,
            storedProvider: this.initialProvider(),
            storedVoice: this.data.voice ?? '',
            voicesMap: this.voicesMap(),
        });
        if (voice !== currentVoice) this.form.patchValue({ voice });
    }

    save(): void {
        if (this.form.invalid || this.saveBlockedByVoice()) return;

        const v = this.form.getRawValue();
        this.dialogRef.close({
            ...v,
            max_execution_time: this.executionTimeInSeconds(v.max_execution_time),
            ...this.voiceSettingsToSave(this.activeProvider(), v),
        } as AgentAdditionalSettingsResult);
    }

    private voiceFormValue(): VoiceFormValue {
        const { openai_config, elevenlabs_config, gemini_config, voice } = this.form.getRawValue();
        return { openai_config, elevenlabs_config, gemini_config, voice };
    }

    /** The voice settings a save emits: only the active provider's config is kept, the others are cleared. */
    private voiceSettingsToSave(provider: RealtimeProvider | null, value: VoiceFormValue): VoiceSettings {
        return {
            voice: value.voice ?? '',
            openai_config: provider === 'openai' ? value.openai_config : null,
            elevenlabs_config: provider === 'elevenlabs' ? value.elevenlabs_config : null,
            gemini_config: provider === 'gemini' ? value.gemini_config : null,
        };
    }

    // The control shows rounded minutes; an unchanged value must not turn e.g. 90s into 120s.
    private executionTimeInSeconds(minutes: number): number {
        const storedSeconds = this.data.max_execution_time;
        return minutes === Math.round(storedSeconds / 60) ? storedSeconds : minutes * 60;
    }

    /** The provider the agent was saved with: the one whose config is set, else OpenAI. */
    private initialProvider(): RealtimeProvider {
        return activeRealtimeProvider(this.data) ?? 'openai';
    }

    protected readonly TabId = TabId;
}
