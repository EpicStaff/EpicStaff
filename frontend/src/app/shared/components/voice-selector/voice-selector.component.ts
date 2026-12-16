import { ChangeDetectionStrategy, Component, EventEmitter, input, model, Output } from '@angular/core';
import { FormsModule, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { ClickOutsideDirective } from '@shared/directives';
import { RealtimeVoice } from '@shared/services';

import { TooltipComponent } from '../tooltip/tooltip.component';

/** The entry that selects "", the provider's default voice. */
const DEFAULT_VOICE_LABEL = 'Default';

@Component({
    selector: 'app-voice-selector',
    imports: [MatTooltip, FormsModule, ReactiveFormsModule, ClickOutsideDirective, TooltipComponent],
    templateUrl: './voice-selector.component.html',
    changeDetection: ChangeDetectionStrategy.Eager,
    styleUrls: ['./voice-selector.component.scss'],
})
export class VoiceSelectorComponent {
    voices = input<RealtimeVoice[]>([]);
    disabled = input<boolean>(false);
    icon = input<string>('help_outline');
    label = input<string>('');
    required = input<boolean>(false);
    tooltipText = input<string>('');
    selectedVoice = model<string>('');

    @Output() voiceChange = new EventEmitter<string>();

    isOpen = false;

    protected readonly defaultVoiceLabel = DEFAULT_VOICE_LABEL;

    toggleDropdown(): void {
        if (!this.disabled()) {
            this.isOpen = !this.isOpen;
        }
    }

    selectVoice(voiceId: string): void {
        this.selectedVoice.set(voiceId);
        this.voiceChange.emit(voiceId);
        this.isOpen = false;
    }

    /** "" stands for the provider's default voice; an id the list does not hold shows as unselected. */
    getSelectedVoiceName(): string {
        if (!this.selectedVoice()) return DEFAULT_VOICE_LABEL;
        const selected = this.voices().find((voice) => voice.id === this.selectedVoice());
        return selected ? selected.name : 'Select a voice';
    }
}
