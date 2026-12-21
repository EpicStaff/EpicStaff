import { _IdGenerator, CdkTrapFocus } from '@angular/cdk/a11y';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { DOCUMENT } from '@angular/common';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    ElementRef,
    EventEmitter,
    inject,
    Injector,
    input,
    model,
    Output,
    viewChild,
} from '@angular/core';
import { FormsModule, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { RealtimeVoice } from '@shared/services';
import { isFocusWithinOrLost } from '@shared/utils';

import { LinkOverlayToModalDialogDirective } from '../../directives/link-overlay-to-modal-dialog.directive';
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
    imports: [
        MatTooltip,
        FormsModule,
        ReactiveFormsModule,
        OverlayModule,
        CdkTrapFocus,
        LinkOverlayToModalDialogDirective,
        TooltipComponent,
    ],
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

    private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');
    private readonly listFocusTrap = viewChild(CdkTrapFocus);
    private readonly popupList = viewChild<ElementRef<HTMLElement>>('popupList');

    isOpen = false;
    /** The list is as wide as the trigger it opens from, measured when it opens. */
    dropdownWidth = 0;

    protected readonly defaultVoiceLabel = DEFAULT_VOICE_LABEL;
    protected readonly dropdownPositions = DROPDOWN_POSITIONS;
    protected readonly listId = inject(_IdGenerator).getId('voice-selector-list-');

    private readonly injector = inject(Injector);
    private readonly document = inject(DOCUMENT);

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
        this.closeToTrigger();
    }

    /** Runs once the list is in the overlay; the focus trap inside it exists only after that render. */
    focusPickedVoice(): void {
        afterNextRender(() => this.listFocusTrap()?.focusTrap.focusInitialElement(), { injector: this.injector });
    }

    /**
     * Escape closes only the list: while it is open its overlay is the topmost one, so the dialog around never sees
     * the key. Closing hands the focus back to the trigger.
     */
    onListKeydown(event: KeyboardEvent): void {
        if (event.key !== 'Escape' || hasModifierKey(event)) return;
        event.preventDefault();
        this.closeToTrigger();
    }

    /** "" stands for the provider's default voice; an id the list does not hold shows as unselected. */
    getSelectedVoiceName(): string {
        if (!this.selectedVoice()) return DEFAULT_VOICE_LABEL;
        const selected = this.voices().find((voice) => voice.id === this.selectedVoice());
        return selected ? selected.name : 'Select a voice';
    }

    /** A click outside lands on the backdrop, which takes the focus to the page; it goes back to the trigger. */
    onBackdropClick(): void {
        this.closeToTrigger();
    }

    /**
     * Closes the list, handing the focus back to the trigger when it is inside the list or already fell to the page.
     * Focus the user put elsewhere stays there.
     */
    private closeToTrigger(): void {
        if (isFocusWithinOrLost(this.document, this.popupList()?.nativeElement)) this.trigger().nativeElement.focus();
        this.isOpen = false;
    }
}
