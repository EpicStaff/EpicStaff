import { Component, computed, effect, input, output, untracked, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { AbstractControl, FormControl, ReactiveFormsModule, ValidationErrors } from '@angular/forms';
import { InputNumberComponent } from '@shared/components';

import { SettingsResettableFieldComponent } from './settings-resettable-field.component';

/** One number preference: its row text, the range the server accepts, and the app default a `null` value means. */
export interface NumberPreference<K extends string = string> {
    readonly key: K;
    readonly label: string;
    readonly hint: string;
    /**
     * What applies while nothing is stored; the field shows it, and a screen reader hears it is the default. `null`:
     * no single value applies (each table or editor keeps its own), so the field stays empty and shows `emptyLabel`.
     */
    readonly appDefault: number | null;
    /** The placeholder of an empty field whose `appDefault` is `null`, naming what applies then. */
    readonly emptyLabel?: string;
    readonly min: number;
    /** `null`: no upper limit. */
    readonly max: number | null;
    /** Whether the field takes decimals, in the units it shows. */
    readonly allowDecimal?: boolean;
    /** The arrows' step, in the units the field shows. */
    readonly stepSize?: number;
    /** Only multiples of it are accepted, in the units the field shows; any other value is marked, as one out of range. */
    readonly multipleOf?: number;
    /**
     * Stored as a fraction (`appDefault`, `min` and `max` too), shown and typed as a percent, as the LLM config dialog
     * shows such a setting.
     */
    readonly percent?: boolean;
    /**
     * What the field says of a value out of range, when naming the range alone would not say why: a bound another
     * field sets. By default it names the range.
     */
    readonly rangeError?: string;
}

/** How many times the stored value the field shows a percent preference. */
const PERCENT_SCALE = 100;

/**
 * The field of a number preference. It always shows the value in effect: the stored one, or the app default (described
 * as the default to a screen reader) while nothing is stored. Typing the app default or clearing the field stores `null`, so the preference
 * keeps following the app default; any other value in range is stored, and a reset button brings the default back.
 * A value outside the range is marked with an inline error and not passed on.
 */
@Component({
    selector: 'app-settings-number-input',
    templateUrl: './settings-number-input.component.html',
    styleUrls: ['./settings-number-input.component.scss'],
    imports: [ReactiveFormsModule, InputNumberComponent, SettingsResettableFieldComponent],
    host: {
        '[class.settings-number-input--named-default]': 'preference().appDefault === null',
    },
})
export class SettingsNumberInputComponent {
    readonly preference = input.required<NumberPreference>();
    /** The stored value; `null` while the app default applies. */
    readonly value = input.required<number | null>();

    readonly valueChange = output<number | null>();

    private readonly field = viewChild.required<InputNumberComponent>('field');

    protected readonly followsDefault = computed(() => this.value() === null);
    /** The default and the range in the units the field shows. */
    protected readonly shown = computed(() => {
        const { appDefault, min, max } = this.preference();
        return {
            appDefault: appDefault === null ? null : this.toShown(appDefault),
            min: this.toShown(min),
            max: max === null ? null : this.toShown(max),
        };
    });
    /**
     * Shown only while the field is emptied, before it gets the default back on blur; with no single default, while
     * the field is empty.
     */
    protected readonly placeholder = computed(() => {
        const appDefault = this.shown().appDefault;
        return appDefault === null ? (this.preference().emptyLabel ?? '') : String(appDefault);
    });
    protected readonly rangeError = computed(() => {
        const { rangeError: ownError, percent, multipleOf } = this.preference();
        if (ownError) return ownError;
        const unit = percent ? '%' : '';
        const { min, max } = this.shown();
        const range =
            max === null ? `Enter ${min}${unit} or more` : `Enter a value from ${min}${unit} to ${max}${unit}`;
        return multipleOf ? `${range}, in steps of ${multipleOf}${unit}` : range;
    });

    /**
     * Shows the value in effect, also after a failed save brings the stored one back. Text the user is still editing
     * stays: an emptied field, the default typed out, or a value out of range is not overwritten.
     */
    private readonly showValueInEffect = effect(() => {
        const value = this.value();
        const appDefault = this.preference().appDefault;
        untracked(() => {
            if (!this.control.valid) return;
            if (this.control.pristine || this.storedValueOf(this.control.value) !== value) {
                const inEffect = value ?? appDefault;
                this.control.setValue(inEffect === null ? null : this.toShown(inEffect), { emitEvent: false });
            }
        });
    });

    /**
     * Checks a value marked out of range again when the range moves (a bound another field sets): one in range now is
     * passed on. A valid value is left alone, so a value in effect is never passed on as a change.
     */
    private readonly recheckOnRangeChange = effect(() => {
        this.shown();
        untracked(() => {
            if (this.control.invalid) this.control.updateValueAndValidity();
        });
    });

    protected readonly control = new FormControl<number | null>(null, (control) => this.outOfRange(control));

    constructor() {
        this.control.valueChanges.pipe(takeUntilDestroyed()).subscribe((shown) => {
            if (!this.control.valid) return;
            const stored = this.storedValueOf(shown);
            if (stored !== this.value()) this.valueChange.emit(stored);
        });
    }

    focus(): void {
        this.field().nativeInput()?.nativeElement.focus();
    }

    /** Leaving an emptied field shows the default it now follows. */
    protected onFocusOut(event: FocusEvent): void {
        const host = event.currentTarget as HTMLElement;
        const appDefault = this.shown().appDefault;
        if (host.contains(event.relatedTarget as Node | null) || this.control.value !== null || appDefault === null) {
            return;
        }
        this.control.setValue(appDefault, { emitEvent: false });
    }

    protected resetToDefault(): void {
        this.control.setValue(this.shown().appDefault, { emitEvent: false });
        this.control.markAsPristine();
        this.valueChange.emit(null);
        // The reset button is disabled now; without this the focus would drop to the top of the page.
        this.focus();
    }

    /** What a shown value stores: `null` for an empty field or the app default itself. */
    private storedValueOf(shown: number | null): number | null {
        if (shown === null || shown === this.shown().appDefault) return null;
        return this.preference().percent ? withoutFloatNoise(shown / PERCENT_SCALE) : shown;
    }

    private toShown(stored: number): number {
        return this.preference().percent ? withoutFloatNoise(stored * PERCENT_SCALE) : stored;
    }

    private outOfRange(control: AbstractControl<number | null>): ValidationErrors | null {
        const value = control.value;
        if (value === null) return null;
        const { min, max } = this.shown();
        if (value < min || (max !== null && value > max)) return { range: true };
        const multipleOf = this.preference().multipleOf;
        return multipleOf && value % multipleOf !== 0 ? { step: true } : null;
    }
}

/** `value` without the digits a float multiplication or division adds, e.g. 0.29 × 100 = 28.999999999999996. */
function withoutFloatNoise(value: number): number {
    return Number(value.toPrecision(12));
}
