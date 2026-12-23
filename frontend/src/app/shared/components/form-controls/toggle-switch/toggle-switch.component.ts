import {
    ChangeDetectionStrategy,
    Component,
    computed,
    ElementRef,
    EventEmitter,
    forwardRef,
    Input,
    input,
    Output,
    signal,
    viewChild,
} from '@angular/core';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';

import { TooltipComponent } from '../../tooltip/tooltip.component';

@Component({
    selector: 'app-toggle-switch',
    templateUrl: './toggle-switch.component.html',
    styleUrls: ['./toggle-switch.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: forwardRef(() => ToggleSwitchComponent),
            multi: true,
        },
    ],
    imports: [TooltipComponent, MatTooltip],
})
export class ToggleSwitchComponent implements ControlValueAccessor {
    icon = input<string>('help_outline');
    label = input<string>('');
    required = input<boolean>(false);
    tooltipText = input<string>('');
    disabled = input<boolean>(false);
    ariaLabel = input<string>('');
    /**
     * Marks the switch unavailable for assistive technology and looks disabled, but keeps it focusable and still
     * emits presses: for a short busy state, where native `disabled` would drop the focus to the page. The host
     * ignores the presses meanwhile.
     */
    readonly ariaDisabled = input<boolean>(false);
    /**
     * Shown on hover instead of the switch's name, e.g. for a switch without a visible label whose tooltip also says
     * what a press does; it then describes the switch for assistive technology too. Null: the name.
     */
    readonly tooltip = input<string | null>(null);
    /** `data-testid` of the inner checkbox, the element a test clicks and reads. */
    readonly inputTestId = input<string | null>(null);

    private checkedState = signal(false);

    // Kept as a plain @Input()/@Output() pair for external API compatibility
    // (banana-in-a-box, formControlName's ControlValueAccessor writeValue,
    // etc.) — internally backed by a signal so the template updates
    // reliably under OnPush regardless of markForCheck timing.
    @Input()
    set checked(value: boolean) {
        this.checkedState.set(value);
    }
    get checked(): boolean {
        return this.checkedState();
    }
    @Output() checkedChange = new EventEmitter<boolean>();

    private readonly checkbox = viewChild.required<ElementRef<HTMLInputElement>>('checkbox');

    private onChange: (value: boolean) => void = () => {};
    private onTouched = () => {};
    private formDisabled = signal(false);

    isDisabled = computed(() => this.disabled() || this.formDisabled());
    /** The switch's accessible name, and its tooltip unless the host gives one. */
    protected readonly fieldName = computed(() => this.ariaLabel() || this.label() || 'Toggle');
    protected readonly hoverText = computed(() => this.tooltip() ?? this.fieldName());

    onToggle() {
        if (this.isDisabled()) return;
        const next = !this.checkedState();
        this.checkedState.set(next);
        this.checkedChange.emit(next);
        this.onChange(next);
        this.onTouched();
    }

    /** Puts the keyboard focus on the switch. */
    focus(): void {
        this.checkbox().nativeElement.focus();
    }

    writeValue(value: boolean): void {
        this.checkedState.set(value);
    }

    registerOnChange(fn: (value: boolean) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        this.formDisabled.set(isDisabled);
    }
}
