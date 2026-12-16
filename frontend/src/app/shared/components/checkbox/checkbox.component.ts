import { CdkMonitorFocus, FocusOrigin } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, computed, forwardRef, input, model, output, signal } from '@angular/core';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';

@Component({
    selector: 'app-checkbox',
    imports: [CdkMonitorFocus, MatTooltip],
    templateUrl: './checkbox.component.html',
    styleUrls: ['./checkbox.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: forwardRef(() => CheckboxComponent),
            multi: true,
        },
    ],
})
export class CheckboxComponent implements ControlValueAccessor {
    indeterminate = input<boolean>(false);
    checked = model<boolean>(false);
    color = input<'primary' | 'secondary'>('secondary');
    disabled = input<boolean>(false);
    /** The box's accessible name, where no visible label sits next to it (a table's row checkbox); also its tooltip. */
    ariaLabel = input<string | null>(null);
    /** The hover text, when it should say more than the label; without it the hover shows `ariaLabel`. */
    tooltip = input<string | null | undefined>(undefined);
    /** Ids of the elements that describe the box (a hint, a problem), space-separated; none by default. */
    ariaDescribedBy = input<string | null>(null);

    changed = output<boolean>();

    /** Disabled by the form control the box is bound to (`control.disable()`). */
    private readonly disabledByForm = signal(false);
    protected readonly isDisabled = computed(() => this.disabled() || this.disabledByForm());

    private onChange: (value: boolean) => void = () => {};
    private onTouched = () => {};

    toggleCheckbox(event: Event): void {
        const input = event.target as HTMLInputElement;
        this.checked.set(input.checked);

        this.onChange(this.checked());
        this.onTouched();
        this.changed.emit(this.checked());
        // A listener may set `checked` back (a "-" box that clears instead of ticking). The browser
        // already ticked the box, and `[checked]` won't rewrite a value it last rendered, so match it here.
        input.checked = this.checked();
    }

    /** The hover shows while the box has the keyboard focus, not after a click, and goes with the focus. */
    protected onFocusChange(origin: FocusOrigin, hover: MatTooltip): void {
        if (origin === 'keyboard') hover.show();
        else if (origin === null) hover.hide();
    }

    /** A click on a disabled box lands on the element around it (the box lets the pointer through); end it there, as
     *  the disabled box would. */
    protected stopClickWhileDisabled(event: Event): void {
        if (this.isDisabled()) event.stopPropagation();
    }

    writeValue(value: boolean): void {
        this.checked.set(value);
    }

    registerOnChange(fn: (value: boolean) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        this.disabledByForm.set(isDisabled);
    }
}
