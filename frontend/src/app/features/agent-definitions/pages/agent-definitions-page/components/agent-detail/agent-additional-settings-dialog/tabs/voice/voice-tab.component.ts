import { CommonModule } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { FormGroup, ReactiveFormsModule } from '@angular/forms';
import {
    BinnedModelConfigNoteComponent,
    CustomInputComponent,
    RadioButtonComponent,
    SelectComponent,
    SelectItem,
    VoiceSelectorComponent,
} from '@shared/components';
import { RealtimeVoice, RealtimeVoicesMap } from '@shared/services';

import { catalogVoices, REALTIME_PROVIDERS, RealtimeProvider } from '../../../../../../../utils/realtime-provider.util';

@Component({
    selector: 'app-voice-tab',
    imports: [
        CommonModule,
        ReactiveFormsModule,
        BinnedModelConfigNoteComponent,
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
    /** That the provider does not offer the selected voice, shown under the picker; null when it does. */
    unofferedVoiceMessage = input<string | null>(null);
    /** The message blocks Save (shown as an error); otherwise the voice is untouched and it is only a warning. */
    unofferedVoiceBlocksSave = input(false);

    providerChange = output<RealtimeProvider>();

    readonly providers = REALTIME_PROVIDERS;

    availableVoices = computed<RealtimeVoice[]>(() => catalogVoices(this.activeProvider(), this.voicesMap()));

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
