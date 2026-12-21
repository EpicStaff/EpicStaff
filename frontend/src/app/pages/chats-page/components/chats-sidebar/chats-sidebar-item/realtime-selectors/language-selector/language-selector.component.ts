import { CdkTrapFocus } from '@angular/cdk/a11y';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { ChangeDetectionStrategy, Component, EventEmitter, Input, Output } from '@angular/core';
import { FormsModule, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { Language } from '@shared/constants';

/** The list opens 5px under the trigger, or above it when there is no room below. */
const DROPDOWN_POSITIONS: ConnectedPosition[] = [
    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 5 },
    { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -5 },
];

@Component({
    selector: 'app-language-selector',
    imports: [FormsModule, ReactiveFormsModule, OverlayModule, CdkTrapFocus, MatTooltip],
    templateUrl: './language-selector.component.html',
    changeDetection: ChangeDetectionStrategy.Eager,
    styleUrls: ['./language-selector.component.scss'],
})
export class LanguageSelectorComponent {
    @Input() selectedLanguage: string | null = 'auto';
    @Input() languages: Language[] = [];
    @Input() label: string = 'Language';
    @Input() disabled: boolean = false;

    @Output() languageChange = new EventEmitter<string | null>();

    isOpen = false;
    /** The list is as wide as the trigger it opens from, measured when it opens. */
    dropdownWidth = 0;

    protected readonly dropdownPositions = DROPDOWN_POSITIONS;

    toggleDropdown(trigger: HTMLElement): void {
        if (this.disabled) return;
        if (!this.isOpen) {
            this.dropdownWidth = trigger.offsetWidth;
        }
        this.isOpen = !this.isOpen;
    }

    selectLanguage(langId: string | null): void {
        this.selectedLanguage = langId;
        this.languageChange.emit(langId);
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

    getSelectedLanguageName(): string {
        const selected = this.languages.find((lang) => lang.id === this.selectedLanguage);
        return selected ? selected.name : 'Select a language';
    }
}
