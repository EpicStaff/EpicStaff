import { NgClass } from '@angular/common';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    ElementRef,
    forwardRef,
    input,
    linkedSignal,
    model,
    output,
    signal,
    viewChild,
} from '@angular/core';
import { ControlValueAccessor, NG_VALIDATORS, NG_VALUE_ACCESSOR, ValidationErrors, Validator } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import {
    formatGroupedNumber,
    formatGroupedValue,
    generateUuid,
    parseGroupedNumber,
    setGroupedInputText,
    skipGroupSeparator,
} from '@shared/utils';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { TooltipComponent } from '../tooltip/tooltip.component';

@Component({
    selector: 'app-input-number',
    templateUrl: './input-number.component.html',
    styleUrls: ['./input-number.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [AppSvgIconComponent, NgClass, TooltipComponent, MatTooltip],
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: forwardRef(() => InputNumberComponent),
            multi: true,
        },
        {
            provide: NG_VALIDATORS,
            useExisting: forwardRef(() => InputNumberComponent),
            multi: true,
        },
    ],
})
export class InputNumberComponent implements ControlValueAccessor, Validator {
    icon = input<string>('help_outline');
    label = input<string>('');
    required = input<boolean>(false);
    tooltipText = input<string>('');
    // accessible name for the field when it has no visible `label` (e.g. a plain text caption next to it)
    ariaLabel = input<string>('');
    /** Ids of what else describes the input, e.g. the `app-validation-errors` saying why it is invalid. */
    ariaDescribedby = input<string | null>(null);
    alwaysShowSteps = input<true>();

    mod = input<'default' | 'small'>('default');
    placeholder = input<string>('Type here');
    invalid = input<boolean>(false);
    disabled = input<boolean>(false);
    min = input<number | null>(null);
    max = input<number | null>(null);
    warningMax = input<number | null>(null);
    warningMessage = input<string>('');
    errorMessage = input<string>('');
    stepSize = input<number>(1);
    /** Lets the user type a decimal point; by default only whole numbers can be typed. */
    allowDecimal = input<boolean>(false);
    /** Shows the value with at least this many decimals (`100` as `100.00`), except while it is being typed. */
    fractionDigits = input<number | null>(null);
    /**
     * Deferred-commit mode: keystrokes don't emit `changed`; the value is parsed, clamped to [min, max]
     * (empty/invalid → min) and committed only on blur or Enter. Lets the user freely clear and retype.
     */
    commitOnBlur = input<boolean>(false);
    value = model<number | null>(null);
    changed = output<number | null>();

    readonly nativeInput = viewChild<ElementRef<HTMLInputElement>>('nativeInput');

    hovered = signal<boolean>(false);
    // Keyboard focus anywhere in the field (input or a step button) shows the steps, so Tab can reach them.
    protected readonly focusWithin = signal(false);
    /** Drawn icons, not text glyphs: a glyph sits on the font's baseline, off the middle of its square. */
    protected readonly stepIconSize = computed(() => (this.mod() === 'small' ? '10px' : '12px'));
    protected readonly stepsShown = computed(() => this.hovered() || this.focusWithin() || !!this.alwaysShowSteps());
    // The browser holds text it cannot parse as a number (e.g. "1.2.3" or a pasted "1,5") and reports it as empty.
    private readonly hasBadInput = signal(false);

    isOutOfRange = computed(() => {
        const value = this.value();
        const min = this.min();
        const max = this.max();

        if (value === null) return false;
        if (min !== null && value < min) return true;
        if (max !== null && value > max) return true;

        return false;
    });

    isInvalid = computed(() => {
        return this.invalid() || this.isOutOfRange() || this.hasBadInput();
    });

    protected readonly text = linkedSignal<number | null, string>({
        source: this.value,
        computation: (value, previous) =>
            previous && parseGroupedNumber(previous.value) === value ? previous.value : this.formatValue(value),
    });

    isAboveWarning = computed(() => {
        const value = this.value();
        const warning = this.warningMax();
        if (value === null || warning === null) return false;
        if (value <= warning) return false;
        if (this.isInvalid()) return false;
        return true;
    });

    /** The error, else the warning, shown under the input; the input points at it via aria-describedby. */
    protected message = computed(() => {
        if (this.isInvalid() && this.errorMessage()) return this.errorMessage();
        if (this.isAboveWarning() && this.warningMessage()) return this.warningMessage();
        return '';
    });
    protected readonly messageId = `input-number-message-${generateUuid()}`;
    /** Its own message (while shown) and whatever else the parent says describes the input. */
    protected readonly describedBy = computed(() => {
        const ids = [this.message() ? this.messageId : null, this.ariaDescribedby()].filter(Boolean);
        return ids.length ? ids.join(' ') : null;
    });
    /** Shown as the input's tooltip. */
    protected readonly fieldName = computed(() => this.label() || this.ariaLabel() || this.placeholder());

    onChange: (value: number | null) => void = () => {};
    onTouched: () => void = () => {};
    private onValidatorChange: () => void = () => {};
    private controlDisabled = signal(false);
    isDisabled = computed(() => this.disabled() || this.controlDisabled());

    protected onInput(event: Event): void {
        const input = event.target as HTMLInputElement;

        // Only decimal fields accept typed separators, so only they can end up with malformed text.
        // Report it as an error instead of passing the empty value on, which would silently clear the field.
        if (this.allowDecimal() && !/^-?\d*(\.\d*)?$/.test(input.value.replace(/\s/g, ''))) {
            this.text.set(input.value);
            if (this.commitOnBlur()) return;
            this.hasBadInput.set(true);
            this.onValidatorChange();
            return;
        }

        const notNumberChars = this.allowDecimal() ? /[^\d.-]/g : /[^\d-]/g;
        const text = formatGroupedNumber(input.value.replace(notNumberChars, '').replace(/(?!^)-/g, ''));
        setGroupedInputText(input, text);
        this.text.set(text);

        // Deferred-commit mode only reads and clamps the typed text on blur/Enter.
        if (this.commitOnBlur()) return;

        this.hasBadInput.set(false);
        this.updateValue(parseGroupedNumber(text));
    }

    protected onInputBlur(): void {
        this.onTouched();
        if (this.commitOnBlur()) this.commitTypedValue();
        else if (this.fractionDigits() !== null && !this.hasBadInput()) this.text.set(this.formatValue(this.value()));
    }

    protected onInputEnter(event: Event): void {
        if (!this.commitOnBlur()) return;
        event.preventDefault();
        this.commitTypedValue();
    }

    /** Reads the native input, parses, clamps to [min, max] (empty/invalid → min), and emits via `updateValue`. */
    private commitTypedValue(): void {
        const el = this.nativeInput()?.nativeElement;
        if (!el) return;
        const min = this.min();
        const max = this.max();
        const floor = min ?? 0;

        let next: number;
        const parsed = parseGroupedNumber(el.value);
        if (parsed === null) {
            next = floor;
        } else {
            next = parsed;
            if (min !== null && next < min) next = min;
            if (max !== null && next > max) next = max;
        }

        if (next !== this.value()) {
            this.updateValue(next);
        }
        this.text.set(this.formatValue(next));
    }

    onStep(direction: 1 | -1 = 1) {
        if (this.isDisabled()) return;
        const current = Number(this.value()) || 0;
        let next = current + this.stepSize() * direction;

        const min = this.min();
        const max = this.max();
        if (min !== null && next < min) next = min;
        if (max !== null && next > max) next = max;

        // Already at the bound: nothing changed, so nothing is emitted and the form stays pristine.
        if (next === this.value()) return;
        this.updateValue(next);
    }

    canStepUp(): boolean {
        const value = this.value();
        const max = this.max();

        if (value === null) {
            return max === null || this.stepSize() <= max;
        }

        return max === null || value < max;
    }

    canStepDown(): boolean {
        const value = this.value();
        const min = this.min();

        if (value === null) {
            return min === null || -this.stepSize() >= min;
        }

        return min === null || value > min;
    }

    onKeyDown(event: KeyboardEvent) {
        if (event.key === 'Enter') {
            this.onInputEnter(event);
            return;
        }
        if (event.key === 'Backspace' || event.key === 'Delete') {
            skipGroupSeparator(event);
            return;
        }
        const allowedKeys = ['Backspace', 'Tab', 'ArrowLeft', 'ArrowRight', 'Delete', 'Home', 'End'];
        if (allowedKeys.includes(event.key)) return;
        // Steps from the input itself, as a native number field does.
        if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
            event.preventDefault();
            this.onStep(event.key === 'ArrowUp' ? 1 : -1);
            return;
        }
        if (this.allowDecimal() && event.key === '.') return;

        if (!/^\d$/.test(event.key)) {
            event.preventDefault();
        }
    }

    protected onFocusOut(event: FocusEvent): void {
        const wrapper = event.currentTarget as HTMLElement;
        if (!wrapper.contains(event.relatedTarget as Node | null)) this.focusWithin.set(false);
    }

    private formatValue(value: number | null): string {
        const digits = this.fractionDigits();
        if (value === null || digits === null) return formatGroupedValue(value);
        // More precise values keep every digit: rounding them only on screen would hide what the form holds.
        const decimals = String(value).split('.')[1]?.length ?? 0;
        return formatGroupedNumber(decimals >= digits ? String(value) : value.toFixed(digits));
    }

    private updateValue(value: number | null) {
        this.value.set(value);
        this.changed.emit(value);
        this.onChange(value);
    }

    writeValue(value: number | null): void {
        this.hasBadInput.set(false);
        this.value.set(value);
        this.text.set(this.formatValue(value));
    }

    validate(): ValidationErrors | null {
        return this.hasBadInput() ? { invalidNumber: true } : null;
    }

    registerOnValidatorChange(fn: () => void): void {
        this.onValidatorChange = fn;
    }

    registerOnChange(fn: (value: number | null) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        this.controlDisabled.set(isDisabled);
    }
}
