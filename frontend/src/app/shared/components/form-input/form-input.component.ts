import {
    AfterViewInit,
    ChangeDetectionStrategy,
    Component,
    ElementRef,
    EventEmitter,
    forwardRef,
    Input,
    input,
    Output,
    signal,
    ViewChild,
} from '@angular/core';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';

import { HelpTooltipComponent } from '../help-tooltip/help-tooltip.component';

let nextInputId = 0;

@Component({
    selector: 'app-custom-input',
    imports: [HelpTooltipComponent, MatTooltipModule],
    template: `
        <div class="form-group">
            @if (label) {
                <div class="label-container">
                    <label [for]="controlId">{{ label }}</label>
                    @if (required) {
                        <span class="required">*</span>
                    }
                    @if (tooltipText) {
                        <app-help-tooltip
                            [text]="tooltipText"
                            position="right"
                            [icon]="isClassIcon ? 'help' : icon"
                            [iconClass]="isClassIcon ? icon : ''"
                            size="18px"
                        />
                    }
                </div>
            }
            @if (readonly()) {
                <span
                    class="readonly-value"
                    [class.readonly-value--empty]="isReadonlyEmpty"
                    >{{ readonlyDisplayValue }}</span
                >
            } @else {
                <div class="input-wrapper">
                    <input
                        #inputEl
                        [type]="effectiveType"
                        [id]="controlId"
                        [name]="name"
                        [attr.autocomplete]="effectiveAutocomplete"
                        [attr.spellcheck]="spellcheck"
                        [attr.aria-label]="ariaLabel() || null"
                        [attr.aria-describedby]="ariaDescribedby()"
                        [attr.aria-invalid]="errorMessage || invalid() ? true : null"
                        [matTooltip]="fieldName"
                        [placeholder]="placeholder"
                        [value]="value"
                        (input)="onInput()"
                        (compositionstart)="composing = true"
                        (compositionend)="composing = false; onInput()"
                        (focus)="focused.set(true)"
                        (blur)="focused.set(false); onTouched(); blur.emit(); scrollToEndIfSecret()"
                        class="text-input"
                        [class.transparent]="transparent()"
                        [class.has-toggle]="hasToggle"
                        [class.masked]="isMasked"
                        [class.error]="errorMessage || invalid()"
                        [disabled]="isDisabled"
                        [style.--active-color]="activeColor"
                    />
                    @if (hasToggle) {
                        <button
                            type="button"
                            class="toggle-visibility"
                            [attr.aria-label]="passwordVisible ? 'Hide password' : 'Show password'"
                            [matTooltip]="passwordVisible ? 'Hide password' : 'Show password'"
                            (click)="togglePasswordVisibility()"
                        >
                            <i [class]="'ti ' + (passwordVisible ? 'ti-eye' : 'ti-eye-off')"></i>
                        </button>
                    }
                </div>
                @if (errorMessage) {
                    <div class="error-message">
                        {{ errorMessage }}
                    </div>
                }
                @if (isSecret && focused() && cautionMessage) {
                    <div class="caution-message">
                        {{ cautionMessage }}
                    </div>
                }
            }
        </div>
    `,
    styles: [
        `
            @use '../../../../styles/diff-value-mark' as diff-value-mark;

            :host {
                width: 100%;
            }

            .form-group {
                .label-container {
                    display: flex;
                    align-items: center;
                    gap: 0.5rem;
                    margin-bottom: 8px;

                    .required {
                        color: var(--color-required-asterisk, var(--accent-color));
                    }
                }

                label {
                    display: block;
                    font-size: 0.875rem;
                    line-height: 130%;
                    color: var(--color-text-secondary);
                    margin: 0;
                }

                .input-wrapper {
                    position: relative;
                    display: flex;
                    align-items: center;
                }

                .text-input {
                    width: 100%;
                    height: var(--control-height-md);
                    padding: 8px 12px;

                    &::-ms-reveal {
                        display: none;
                    }
                    background-color: var(--color-input-background);
                    border: 1px solid var(--color-input-border);
                    border-radius: var(--radius-lg);
                    color: var(--color-text-primary);
                    font-size: 0.875rem;
                    transition: border-color 0.2s ease;

                    &.transparent {
                        background-color: var(--color-input-transparent);
                    }

                    &::placeholder {
                        color: var(--color-input-text-placeholder);
                    }

                    &.masked {
                        -webkit-text-security: disc;
                    }

                    &.has-toggle {
                        padding-right: 36px;
                    }

                    &:focus {
                        outline: none;
                        border-color: var(--active-color, #685fff);
                    }

                    &.error {
                        border-color: #ef4444;
                    }

                    &:disabled {
                        color: var(--color-text-disabled);
                        cursor: not-allowed;
                    }
                }

                .toggle-visibility {
                    position: absolute;
                    right: 13px;
                    background: none;
                    border: none;
                    padding: 0;
                    cursor: pointer;
                    color: rgba(255, 255, 255, 0.5);
                    display: flex;
                    align-items: center;
                    transition: color 0.2s ease;

                    &:is(:hover, :focus-visible) {
                        color: rgba(255, 255, 255, 0.9);
                    }

                    i {
                        font-size: 1rem;
                    }
                }

                .error-message {
                    color: #ef4444;
                    font-size: 0.75rem;
                    margin-top: 4px;
                    line-height: 1.4;
                }

                .caution-message {
                    margin-top: 6px;
                    padding: 0.625rem;
                    background-color: rgba(104, 95, 255, 0.1);
                    border-radius: 4px;
                    border-left: 3px solid #685fff;
                    font-size: 0.75rem;
                    color: #ffffffb3;
                }

                .readonly-value {
                    color: var(--color-text-primary);
                    font-size: 0.875rem;
                    word-break: break-word;
                    white-space: pre-wrap;

                    &--empty {
                        color: var(--color-text-secondary);
                    }
                }
            }

            // Version diff: a changed read-only value, boxed like an input so every marked value has one width.
            // Keep last: it overrides the read-only value's own look above.
            @include diff-value-mark.marked('.readonly-value', $draws-box: true, $display: block);
        `,
    ],
    changeDetection: ChangeDetectionStrategy.Eager,
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: forwardRef(() => CustomInputComponent),
            multi: true,
        },
    ],
})
export class CustomInputComponent implements ControlValueAccessor, AfterViewInit {
    @ViewChild('inputEl') inputEl!: ElementRef<HTMLInputElement>;

    @Input() label: string = '';
    @Input() placeholder: string = '';
    @Input() type: 'text' | 'secret' | 'password' = 'text';
    /** Unique by default, so the label is tied to the input (`for`) even when the caller sets no id. */
    @Input() id: string = `app-custom-input-${nextInputId++}`;
    @Input() name: string = '';
    @Input() autocomplete: string | null = null;
    @Input() spellcheck: boolean = false;
    @Input() autofocus: boolean = false;
    @Input() tooltipText: string = '';
    @Input() icon: string = 'help';
    @Input() required: boolean = false;
    @Input() activeColor: string = '#685fff';
    @Input() errorMessage: string = '';
    @Input() cautionMessage: string = '';
    /** Shows the invalid state when the error is said elsewhere (e.g. `app-validation-errors` under the input). */
    readonly invalid = input<boolean>(false);
    transparent = input<boolean>(false);
    readonly = input<boolean>(false);
    readonlyEmptyPlaceholder = input<string>('—');
    readonly ariaLabel = input<string>('');
    /** Ids of what describes the input, e.g. the `app-validation-errors` saying why it is invalid. */
    readonly ariaDescribedby = input<string | null>(null);

    @Output() blur = new EventEmitter<void>();

    focused = signal<boolean>(false);

    passwordVisible: boolean = false;
    protected composing = false;

    protected get controlId(): string {
        return this.id || this.autoId;
    }

    private readonly autoId = `app-custom-input-${++nextInputId}`;

    private readonly supportsTextSecurity: boolean =
        typeof CSS !== 'undefined' &&
        typeof CSS.supports === 'function' &&
        CSS.supports('-webkit-text-security', 'disc');

    private _value: string = '';
    private _disabled: boolean = false;
    private _controlDisabled: boolean = false;

    onChange: (value: string) => void = () => {};
    onTouched: () => void = () => {};

    get value(): string {
        return this._value;
    }

    set value(val: string) {
        this._value = val;
        this.onChange(val);
    }

    @Input()
    get disabled(): boolean {
        return this._disabled;
    }

    set disabled(val: boolean) {
        this._disabled = val;
    }

    get isDisabled(): boolean {
        return this._disabled || this._controlDisabled;
    }

    /** The input's tooltip. */
    get fieldName(): string {
        return this.label || this.ariaLabel() || this.placeholder;
    }

    get isSecret(): boolean {
        return this.type === 'secret';
    }

    get isPassword(): boolean {
        return this.type === 'password';
    }

    get effectiveType(): string {
        return this.isPassword && this.passwordVisible ? 'text' : this.type;
    }

    get isMasked(): boolean {
        return this.isPassword && !this.passwordVisible && this.supportsTextSecurity;
    }

    get hasToggle(): boolean {
        return this.isPassword;
    }

    get effectiveAutocomplete(): string | null {
        return this.autocomplete;
    }

    get isClassIcon(): boolean {
        return !!this.icon && this.icon.trim().includes(' ');
    }

    get isReadonlyEmpty(): boolean {
        if (this.isSecret || this.isPassword) {
            return !this._value;
        }
        return !this._value?.length;
    }

    get readonlyDisplayValue(): string {
        if (this.isSecret || this.isPassword) {
            return this._value ? '••••••••' : this.readonlyEmptyPlaceholder();
        }
        return this._value?.length ? this._value : this.readonlyEmptyPlaceholder();
    }

    togglePasswordVisibility(): void {
        this.passwordVisible = !this.passwordVisible;
    }

    writeValue(value: string): void {
        this._value = value || '';
        if (this.isSecret) {
            queueMicrotask(() => this.scrollToEndIfSecret());
        }
    }

    scrollToEndIfSecret(): void {
        if (!this.isSecret) return;
        const el = this.inputEl?.nativeElement;
        if (el) {
            el.scrollLeft = el.scrollWidth;
        }
    }

    registerOnChange(fn: (value: string) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    protected onInput(): void {
        if (this.composing) return;
        this.value = this.inputEl.nativeElement.value;
    }

    setDisabledState(isDisabled: boolean): void {
        this._controlDisabled = isDisabled;
    }

    ngAfterViewInit(): void {
        if (this.autofocus) {
            queueMicrotask(() => this.inputEl?.nativeElement.focus());
        }
        if (this.isSecret) {
            queueMicrotask(() => this.scrollToEndIfSecret());
        }
    }
}
