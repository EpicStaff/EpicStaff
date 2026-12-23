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
    Input,
    Output,
    viewChild,
} from '@angular/core';
import { FormsModule, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { Language } from '@shared/constants';
import { LinkOverlayToModalDialogDirective } from '@shared/directives';
import { isFocusWithinOrLost } from '@shared/utils';

/** The list opens 5px under the trigger, or above it when there is no room below. */
const DROPDOWN_POSITIONS: ConnectedPosition[] = [
    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 5 },
    { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -5 },
];

@Component({
    selector: 'app-language-selector',
    imports: [
        FormsModule,
        ReactiveFormsModule,
        OverlayModule,
        CdkTrapFocus,
        LinkOverlayToModalDialogDirective,
        MatTooltip,
    ],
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

    private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');
    private readonly listFocusTrap = viewChild(CdkTrapFocus);
    private readonly popupList = viewChild<ElementRef<HTMLElement>>('popupList');

    isOpen = false;
    /** The list is as wide as the trigger it opens from, measured when it opens. */
    dropdownWidth = 0;

    protected readonly dropdownPositions = DROPDOWN_POSITIONS;
    protected readonly listId = inject(_IdGenerator).getId('language-selector-list-');

    private readonly injector = inject(Injector);
    private readonly document = inject(DOCUMENT);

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
        this.closeToTrigger();
    }

    /** Runs once the list is in the overlay; the focus trap inside it exists only after that render. */
    focusPickedLanguage(): void {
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

    getSelectedLanguageName(): string {
        const selected = this.languages.find((lang) => lang.id === this.selectedLanguage);
        return selected ? selected.name : 'Select a language';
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
