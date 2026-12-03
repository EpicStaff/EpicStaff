import { Component, computed, effect, input, output, untracked, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { AbstractControl, FormControl, ReactiveFormsModule, ValidationErrors } from '@angular/forms';
import { CustomInputComponent } from '@shared/components';

import { SettingsResettableFieldComponent } from './settings-resettable-field.component';

/** One text preference: its row text, the longest value the server accepts, and the app default a `null` value means. */
export interface TextPreference<K extends string = string> {
    readonly key: K;
    readonly label: string;
    /** The row's hint; a field shown in a row of several (a provider's voice) leaves it to that row. */
    readonly hint?: string;
    /** What applies while nothing is stored, and the field shows; `null` when the app sets nothing, so it stays empty. */
    readonly appDefault: string | null;
    readonly maxLength: number;
    /** Shown while the field is empty; by default the app default. */
    readonly placeholder?: string;
}

/**
 * The field of a text preference, as `app-settings-number-input` is for a number: it always shows the value in effect,
 * the stored one or the app default (described as the default to a screen reader). Clearing the field or typing the app
 * default stores `null`, so the preference keeps following the app default; any other value is stored without the
 * spaces around it, and a reset button brings the default back. A value too long is marked and not passed on.
 */
@Component({
    selector: 'app-settings-text-input',
    templateUrl: './settings-text-input.component.html',
    styleUrls: ['./settings-text-input.component.scss'],
    imports: [ReactiveFormsModule, CustomInputComponent, SettingsResettableFieldComponent],
})
export class SettingsTextInputComponent {
    readonly preference = input.required<TextPreference>();
    /** The stored value; `null` while the app default applies. */
    readonly value = input.required<string | null>();

    readonly valueChange = output<string | null>();

    private readonly field = viewChild.required<CustomInputComponent>('field');

    protected readonly followsDefault = computed(() => this.value() === null);
    protected readonly placeholder = computed(
        () => this.preference().placeholder ?? this.preference().appDefault ?? ''
    );
    protected readonly lengthError = computed(() => `Enter at most ${this.preference().maxLength} characters`);

    /**
     * Shows the value in effect, also after a failed save brings the stored one back. Text the user is still editing
     * stays: an emptied field, the default typed out, or a value too long is not overwritten.
     */
    private readonly showValueInEffect = effect(() => {
        const value = this.value();
        const appDefault = this.preference().appDefault;
        untracked(() => {
            if (!this.control.valid) return;
            if (this.control.pristine || this.storedValueOf(this.control.value) !== value) {
                this.control.setValue(value ?? appDefault ?? '', { emitEvent: false });
            }
        });
    });

    protected readonly control = new FormControl<string>('', {
        nonNullable: true,
        validators: (control) => this.tooLong(control),
    });

    constructor() {
        this.control.valueChanges.pipe(takeUntilDestroyed()).subscribe((text) => {
            if (!this.control.valid) return;
            const stored = this.storedValueOf(text);
            if (stored !== this.value()) this.valueChange.emit(stored);
        });
    }

    focus(): void {
        this.field().inputEl.nativeElement.focus();
    }

    /** Leaving an emptied field shows the default it now follows. */
    protected onFocusOut(event: FocusEvent): void {
        const host = event.currentTarget as HTMLElement;
        if (host.contains(event.relatedTarget as Node | null) || this.control.value.trim() !== '') return;
        this.control.setValue(this.preference().appDefault ?? '', { emitEvent: false });
    }

    protected resetToDefault(): void {
        this.control.setValue(this.preference().appDefault ?? '', { emitEvent: false });
        this.control.markAsPristine();
        this.valueChange.emit(null);
        // The reset button is disabled now; without this the focus would drop to the top of the page.
        this.focus();
    }

    /** What a shown text stores: `null` for a blank field or the app default itself. */
    private storedValueOf(text: string): string | null {
        const trimmed = text.trim();
        return trimmed === '' || trimmed === this.preference().appDefault ? null : trimmed;
    }

    private tooLong(control: AbstractControl<string>): ValidationErrors | null {
        // Checked before the preference: the empty control is validated as it is created, before the inputs are set.
        const length = control.value.trim().length;
        if (length === 0) return null;
        return length > this.preference().maxLength ? { maxlength: true } : null;
    }
}
