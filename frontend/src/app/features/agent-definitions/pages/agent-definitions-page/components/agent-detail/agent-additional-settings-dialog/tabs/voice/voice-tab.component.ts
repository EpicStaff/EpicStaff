import { CommonModule } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { FormGroup, ReactiveFormsModule } from '@angular/forms';
import {
    CustomInputComponent,
    RadioButtonComponent,
    SelectComponent,
    SelectItem,
    VoiceSelectorComponent,
} from '@shared/components';
import { RealtimeVoice, RealtimeVoicesMap } from '@shared/services';

export type RealtimeProvider = 'openai' | 'elevenlabs' | 'gemini';

/** The voice providers, in the order the picker shows them. */
export const REALTIME_PROVIDERS: SelectItem<RealtimeProvider>[] = [
    { value: 'openai', name: 'OpenAI' },
    { value: 'elevenlabs', name: 'ElevenLabs' },
    { value: 'gemini', name: 'Gemini' },
];

@Component({
    selector: 'app-voice-tab',
    imports: [
        CommonModule,
        ReactiveFormsModule,
        SelectComponent,
        VoiceSelectorComponent,
        RadioButtonComponent,
        CustomInputComponent,
    ],
    templateUrl: './voice-tab.component.html',
    styleUrls: ['../tab.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class VoiceTabComponent {
    form = input.required<FormGroup>();
    activeProvider = input<RealtimeProvider | null>(null);
    openaiConfigItems = input<SelectItem[]>([]);
    elevenLabsConfigItems = input<SelectItem[]>([]);
    geminiConfigItems = input<SelectItem[]>([]);
    /** The voice catalog by provider; null until it loads. */
    voicesMap = input.required<Partial<RealtimeVoicesMap> | null>();
    /** The voice catalog could not be loaded. */
    voicesError = input(false);
    /** Why the selected voice cannot be saved, shown under the picker; null when it can. */
    unofferedVoiceMessage = input<string | null>(null);

    providerChange = output<RealtimeProvider>();

    readonly providers = REALTIME_PROVIDERS;

    availableVoices = computed<RealtimeVoice[]>(() => {
        const provider = this.activeProvider();
        if (!provider || provider === 'elevenlabs') return [];
        return this.voicesMap()?.[provider] ?? [];
    });

    onProviderSelect(provider: unknown): void {
        this.providerChange.emit(provider as RealtimeProvider);
    }

    voiceError(): string {
        return this.form().get('voice')?.hasError('maxlength') ? 'Voice ID must be at most 100 characters.' : '';
    }

    onVoiceChange(voiceId: string): void {
        this.form().patchValue({ voice: voiceId });
    }
}
