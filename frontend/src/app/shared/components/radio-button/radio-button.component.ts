import {
    AfterViewInit,
    ChangeDetectionStrategy,
    Component,
    computed,
    ElementRef,
    forwardRef,
    inject,
    input,
    model,
    signal,
    viewChildren,
} from '@angular/core';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { TooltipComponent } from '../tooltip/tooltip.component';

type RadioOption<T = unknown> = {
    value: T;
    label?: string;
    name?: string;
    icon?: string;
    tooltip?: string;
};

@Component({
    selector: 'app-radio-button',
    templateUrl: './radio-button.component.html',
    styleUrls: ['./radio-button.component.scss'],
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: forwardRef(() => RadioButtonComponent),
            multi: true,
        },
    ],
    imports: [TooltipComponent, AppSvgIconComponent, MatTooltipModule],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class RadioButtonComponent implements ControlValueAccessor, AfterViewInit {
    icon = input<string>('help_outline');
    label = input<string>('');
    required = input<boolean>(false);
    tooltipText = input<string>('');

    mod = input<'default' | 'segmented'>('default');
    size = input<'default' | 'small'>('default');
    options = input.required<RadioOption[]>();
    disabled = input(false);
    autofocus = input<boolean>(false);

    private readonly hostElement = inject<ElementRef<HTMLElement>>(ElementRef);

    value = model<unknown | null>(null);

    private readonly optionButtons = viewChildren<ElementRef<HTMLButtonElement>>('optionButton');

    private _disabled = signal(false);
    isDisabled = computed(() => this.disabled() || this._disabled());

    activeIndex = computed(() => {
        const idx = this.options().findIndex((o) => o.value === this.value());
        return idx === -1 ? 0 : idx;
    });

    sliderTransform = computed(() => `translateX(${this.activeIndex() * 100}%)`);

    private onChange: (value: unknown) => void = () => {};
    private onTouched: () => void = () => {};

    writeValue(value: unknown | null): void {
        this.value.set(value);
    }

    registerOnChange(fn: (value: unknown) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        this._disabled.set(isDisabled);
    }

    /**
     * Puts the focus on the option of `value`: by default the picked one, or the first while none is picked. Pass the
     * value a caller just set when the binding has not reached the buttons yet.
     */
    focus(value: unknown = this.value()): void {
        const index = Math.max(
            0,
            this.options().findIndex((option) => option.value === value)
        );
        this.optionButtons()[index]?.nativeElement.focus();
    }

    ngAfterViewInit(): void {
        if (this.autofocus()) {
            queueMicrotask(() => {
                const firstButton =
                    this.hostElement.nativeElement.querySelector<HTMLButtonElement>('button:not([disabled])');
                firstButton?.focus();
            });
        }
    }

    select(option: RadioOption): void {
        if (this.isDisabled()) return;

        this.value.set(option.value);
        this.onChange(option.value);
        this.onTouched();
    }
}
