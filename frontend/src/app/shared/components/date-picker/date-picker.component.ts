import { _IdGenerator, CdkTrapFocus } from '@angular/cdk/a11y';
import { Overlay, OverlayModule, OverlayPositionBuilder, OverlayRef } from '@angular/cdk/overlay';
import { TemplatePortal } from '@angular/cdk/portal';
import { DatePipe } from '@angular/common';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    forwardRef,
    inject,
    input,
    signal,
    ViewChild,
    ViewContainerRef,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ControlValueAccessor, FormsModule, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { linkOverlayToModalDialog } from '@shared/utils';
import { filter } from 'rxjs';

import { TooltipComponent } from '../tooltip/tooltip.component';

const MONTH_NAMES = [
    'January',
    'February',
    'March',
    'April',
    'May',
    'June',
    'July',
    'August',
    'September',
    'October',
    'November',
    'December',
];

export const WEEKDAY_LABELS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

export interface DayCell {
    day: number | null;
    date: Date | null;
    isToday: boolean;
    isSelected: boolean;
    isPast: boolean;
    isOutOfRange: boolean;
}

/** Parse dd.mm.yyyy string into a Date, or null if invalid. */
function parseDate(value: string): Date | null {
    const match = value.match(/^(\d{2})\.(\d{2})\.(\d{4})$/);
    if (!match) return null;
    const d = parseInt(match[1], 10);
    const m = parseInt(match[2], 10) - 1;
    const y = parseInt(match[3], 10);
    const date = new Date(y, m, d);
    if (date.getFullYear() !== y || date.getMonth() !== m || date.getDate() !== d) return null;
    return date;
}

/** Format a Date as dd.mm.yyyy. */
function formatDate(date: Date): string {
    const d = String(date.getDate()).padStart(2, '0');
    const m = String(date.getMonth() + 1).padStart(2, '0');
    const y = String(date.getFullYear());
    return `${d}.${m}.${y}`;
}

let nextLimitErrorId = 0;

@Component({
    selector: 'app-date-picker',
    imports: [FormsModule, OverlayModule, TooltipComponent, MatTooltip, CdkTrapFocus, DatePipe],
    templateUrl: './date-picker.component.html',
    styleUrls: ['./date-picker.component.scss'],
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: forwardRef(() => DatePickerComponent),
            multi: true,
        },
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DatePickerComponent implements ControlValueAccessor {
    label = input<string>('');
    placeholder = input<string>('dd.mm.yyyy');
    tooltipText = input<string>('');
    activeColor = input<string>('');
    errorMessage = input<string>('');
    required = input<boolean>(false);
    allowPastDates = input<boolean>(false);
    /** Lets the calendar grow wider than a narrow trigger; by default it matches the trigger width. */
    dropdownMinWidth = input<number | null>(null);
    /** Earliest selectable date, dd.mm.yyyy (like the field itself). */
    minDate = input<string>('');
    /** Latest selectable date, dd.mm.yyyy. */
    maxDate = input<string>('');
    /** Readonly mode: renders the current date as plain text (no calendar, no editing). */
    readonly = input<boolean>(false);

    selectedDate = signal<Date | null>(null);
    viewDate = signal<Date>(new Date());
    inputValue = signal<string>('');
    inputError = signal<string>('');
    dropdownWidth = signal<number>(0);
    isOpen = signal<boolean>(false);
    protected readonly calendarId = inject(_IdGenerator).getId('date-picker-calendar-');
    isDisabled = signal<boolean>(false);

    readonly weekdays = WEEKDAY_LABELS;

    viewMonthYear = computed<string>(() => {
        const d = this.viewDate();
        return `${MONTH_NAMES[d.getMonth()]} ${d.getFullYear()}`;
    });

    resolvedActiveColor = computed<string>(() => this.activeColor() || '#685fff');
    /** The input's accessible name and tooltip: the label shown above it isn't tied to it. */
    protected readonly fieldName = computed(() => this.label() || 'Date');

    protected readonly limitErrorId = `date-picker-limit-error-${nextLimitErrorId++}`;

    private readonly minLimit = computed(() => parseDate(this.minDate()));
    private readonly maxLimit = computed(() => parseDate(this.maxDate()));

    private readonly limitMessage = computed(() => {
        const min = this.minLimit() ? this.minDate() : '';
        const max = this.maxLimit() ? this.maxDate() : '';
        if (min && max) return `Enter a date from ${min} to ${max}`;
        if (min) return `Enter a date on or after ${min}`;
        if (max) return `Enter a date on or before ${max}`;
        return '';
    });

    /** Text shown below a field with limits; the generic input errors only colour the border. */
    protected readonly limitError = computed(() => {
        const message = this.limitMessage();
        return message && this.inputError() === message ? message : '';
    });

    dayCells = computed<DayCell[]>(() => {
        const view = this.viewDate();
        const selected = this.selectedDate();
        const todayMidnight = new Date();
        todayMidnight.setHours(0, 0, 0, 0);

        const year = view.getFullYear();
        const month = view.getMonth();

        // Sunday-start: Sun=0 … Sat=6, matches getDay() directly
        const firstDow = new Date(year, month, 1).getDay();
        const leadingEmpties = firstDow;
        const daysInMonth = new Date(year, month + 1, 0).getDate();

        const cells: DayCell[] = [];

        for (let i = 0; i < leadingEmpties; i++) {
            cells.push({
                day: null,
                date: null,
                isToday: false,
                isSelected: false,
                isPast: false,
                isOutOfRange: false,
            });
        }

        for (let d = 1; d <= daysInMonth; d++) {
            const date = new Date(year, month, d);
            const isToday = date.getTime() === todayMidnight.getTime();
            const isPast = !this.allowPastDates() && date.getTime() < todayMidnight.getTime();
            const isSelected = selected
                ? selected.getFullYear() === year && selected.getMonth() === month && selected.getDate() === d
                : false;
            cells.push({ day: d, date, isToday, isSelected, isPast, isOutOfRange: this.isOutOfRange(date) });
        }

        return cells;
    });

    @ViewChild('triggerEl') triggerEl!: ElementRef<HTMLDivElement>;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    @ViewChild('dropdownTemplate') dropdownTemplate!: any;
    @ViewChild('dateInputEl') private dateInputEl?: ElementRef<HTMLInputElement>;

    private overlayRef: OverlayRef | null = null;
    private overlay = inject(Overlay);
    private overlayPositionBuilder = inject(OverlayPositionBuilder);
    private vcr = inject(ViewContainerRef);
    private readonly destroyRef = inject(DestroyRef);
    // Disposing the overlay also completes its event streams; the subscriptions end with the component too.
    private readonly disposeOverlayOnDestroy = this.destroyRef.onDestroy(() => this.overlayRef?.dispose());

    private onChange: (v: string) => void = () => {};
    private onTouched: () => void = () => {};

    onDateInput(raw: string): void {
        if (this.readonly()) return;
        const el = this.dateInputEl?.nativeElement;
        const rawCaret = el?.selectionStart ?? null;

        const digits = raw.replace(/\D/g, '').slice(0, 8);
        let formatted: string;
        if (digits.length >= 5) {
            formatted = `${digits.slice(0, 2)}.${digits.slice(2, 4)}.${digits.slice(4)}`;
        } else if (digits.length >= 3) {
            formatted = `${digits.slice(0, 2)}.${digits.slice(2)}`;
        } else {
            formatted = digits;
        }

        const changed = formatted !== this.inputValue();
        this.inputValue.set(formatted);
        this.onInput();

        if (changed && rawCaret !== null && el) {
            const digitsBeforeCaret = raw.slice(0, rawCaret).replace(/\D/g, '').length;
            const len = formatted.length;
            let newCaret: number;
            if (len < 3) {
                // No dots yet — direct digit count
                newCaret = Math.min(digitsBeforeCaret, len);
            } else if (len < 6) {
                // One dot at index 2
                newCaret = digitsBeforeCaret <= 2 ? digitsBeforeCaret : Math.min(digitsBeforeCaret + 1, len);
            } else {
                // Two dots at indices 2 and 5
                if (digitsBeforeCaret <= 2) newCaret = digitsBeforeCaret;
                else if (digitsBeforeCaret <= 4) newCaret = Math.min(digitsBeforeCaret + 1, len);
                else newCaret = Math.min(digitsBeforeCaret + 2, len);
            }
            setTimeout(() => el.setSelectionRange(newCaret, newCaret));
        }
    }

    /** With limits set, a half-typed or empty date is an error once the user is done typing, not on every key. */
    protected showLimitErrorIfIncomplete(): void {
        const message = this.limitMessage();
        if (!message || this.readonly() || parseDate(this.inputValue())) return;
        this.inputError.set(message);
    }

    onEnterKey(): void {
        this.showLimitErrorIfIncomplete();
        if (this.isOpen()) {
            this.close();
        }
    }

    onInput(): void {
        const val = this.inputValue();

        if (!val) {
            this.selectedDate.set(null);
            this.inputError.set('');
            this.onChange(val);
            return;
        }

        // Only validate once the field looks like a complete date
        if (!/^\d{2}\.\d{2}\.\d{4}$/.test(val)) {
            this.inputError.set('');
            this.onChange(val);
            return;
        }

        const parsed = parseDate(val);
        if (!parsed) {
            this.inputError.set(this.limitMessage() || 'Invalid date');
            this.selectedDate.set(null);
            this.onChange(val);
            return;
        }

        if (!this.allowPastDates()) {
            const todayMidnight = new Date();
            todayMidnight.setHours(0, 0, 0, 0);
            if (parsed.getTime() < todayMidnight.getTime()) {
                this.inputError.set('Date must be today or later');
                this.selectedDate.set(null);
                this.onChange(val);
                return;
            }
        }

        if (this.isOutOfRange(parsed)) {
            this.inputError.set(this.limitMessage());
            this.selectedDate.set(null);
            this.onChange(val);
            return;
        }

        this.inputError.set('');
        this.selectedDate.set(parsed);
        this.viewDate.set(new Date(parsed.getFullYear(), parsed.getMonth(), 1));
        this.onChange(val);
    }

    selectDay(cell: DayCell): void {
        if (this.readonly()) return;
        if (!cell.date || cell.isOutOfRange || (!this.allowPastDates() && cell.isPast)) return;
        this.selectedDate.set(cell.date);
        this.inputError.set('');
        const formatted = formatDate(cell.date);
        this.inputValue.set(formatted);
        this.onChange(formatted);
        this.onTouched();
        this.close();
    }

    prevMonth(): void {
        const d = this.viewDate();
        this.viewDate.set(new Date(d.getFullYear(), d.getMonth() - 1, 1));
    }

    nextMonth(): void {
        const d = this.viewDate();
        this.viewDate.set(new Date(d.getFullYear(), d.getMonth() + 1, 1));
    }

    openDropdown(): void {
        if (this.isOpen() || this.isDisabled() || this.readonly()) return;

        const positionStrategy = this.overlayPositionBuilder
            .flexibleConnectedTo(this.triggerEl)
            .withPositions([
                {
                    originX: 'start',
                    originY: 'bottom',
                    overlayX: 'start',
                    overlayY: 'top',
                    offsetY: 4,
                },
                {
                    originX: 'start',
                    originY: 'top',
                    overlayX: 'start',
                    overlayY: 'bottom',
                    offsetY: -4,
                },
                // Right-aligned fallbacks for a calendar wider than its trigger near the viewport edge.
                {
                    originX: 'end',
                    originY: 'bottom',
                    overlayX: 'end',
                    overlayY: 'top',
                    offsetY: 4,
                },
                {
                    originX: 'end',
                    originY: 'top',
                    overlayX: 'end',
                    overlayY: 'bottom',
                    offsetY: -4,
                },
            ])
            .withPush(false);

        this.dropdownWidth.set(this.triggerEl.nativeElement.offsetWidth);

        this.overlayRef = this.overlay.create({
            positionStrategy,
            scrollStrategy: this.overlay.scrollStrategies.reposition(),
            hasBackdrop: true,
            backdropClass: 'transparent-backdrop',
        });
        linkOverlayToModalDialog(this.overlayRef, this.triggerEl.nativeElement);

        this.overlayRef
            .backdropClick()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.close());
        this.overlayRef
            .keydownEvents()
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.close());
        const portal = new TemplatePortal(this.dropdownTemplate, this.vcr);
        this.overlayRef.attach(portal);
        this.isOpen.set(true);
    }

    toggleDropdown(): void {
        if (this.readonly()) return;
        if (this.isOpen()) {
            this.close();
        } else {
            this.openDropdown();
        }
    }

    close(): void {
        if (this.overlayRef) {
            this.overlayRef.dispose();
            this.overlayRef = null;
        }
        this.onTouched();
        this.isOpen.set(false);
    }

    private isOutOfRange(date: Date): boolean {
        const min = this.minLimit();
        const max = this.maxLimit();
        return (!!min && date < min) || (!!max && date > max);
    }

    // ControlValueAccessor
    writeValue(value: string): void {
        this.inputError.set('');
        if (value) {
            const parsed = parseDate(value);
            if (parsed) {
                this.selectedDate.set(parsed);
                this.viewDate.set(new Date(parsed.getFullYear(), parsed.getMonth(), 1));
            }
            this.inputValue.set(value);
        } else {
            this.selectedDate.set(null);
            this.inputValue.set('');
        }
    }

    registerOnChange(fn: (v: string) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        this.isDisabled.set(isDisabled);
    }
}
