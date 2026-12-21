import { CdkTrapFocus } from '@angular/cdk/a11y';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { ChangeDetectionStrategy, Component, EventEmitter, input, model, Output } from '@angular/core';
import { FormsModule, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { RealtimeVoice } from '@shared/services';

import { TooltipComponent } from '../tooltip/tooltip.component';

/** The entry that selects "", the provider's default voice. */
const DEFAULT_VOICE_LABEL = 'Default';

/** The list opens 5px under the trigger, or above it when there is no room below. */
const DROPDOWN_POSITIONS: ConnectedPosition[] = [
    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 5 },
    { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -5 },
];

@Component({
    selector: 'app-voice-selector',
    imports: [MatTooltip, FormsModule, ReactiveFormsModule, OverlayModule, CdkTrapFocus, TooltipComponent],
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
    /** The list is as wide as the trigger it opens from, measured when it opens. */
    dropdownWidth = 0;

    protected readonly defaultVoiceLabel = DEFAULT_VOICE_LABEL;
    protected readonly dropdownPositions = DROPDOWN_POSITIONS;

    toggleDropdown(trigger: HTMLElement): void {
        if (this.disabled()) return;
        if (!this.isOpen) {
            this.dropdownWidth = trigger.offsetWidth;
        }
        this.isOpen = !this.isOpen;
    }

    selectVoice(voiceId: string): void {
        this.selectedVoice.set(voiceId);
        this.voiceChange.emit(voiceId);
        this.isOpen = false;
    }

    /**
     * Escape closes only the list: while it is open its overlay is the topmost one, so the dialog around never sees
     * the key. Closing hands the focus back to the trigger.
     */
    onListKeydown(event: KeyboardEvent): void {
        if (event.key !== 'Escape' || hasModifierKey(event)) return;
        event.preventDefault();
        this.isOpen = false;
    }

    /** "" stands for the provider's default voice; an id the list does not hold shows as unselected. */
    getSelectedVoiceName(): string {
        if (!this.selectedVoice()) return DEFAULT_VOICE_LABEL;
        const selected = this.voices().find((voice) => voice.id === this.selectedVoice());
        return selected ? selected.name : 'Select a voice';
    }
}
