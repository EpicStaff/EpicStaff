import { CdkTrapFocus } from '@angular/cdk/a11y';
import {
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    EventEmitter,
    Input,
    Output,
    signal,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, GRAPH_SESSION_STATUS_VIEWS, STATUS_BADGE_TONE_COLORS } from '@shared/components';
import { ClickOutsideDirective } from '@shared/directives';
import { GraphSessionStatus } from '@shared/models';

interface StatusOption {
    value: string;
    label: string;
    /** The status colour of the option's mark; `null` for "All", which has no mark. */
    color: string | null;
    /** `null` with a colour: a stopped run's square. */
    icon: string | null;
}

function statusOption(status: GraphSessionStatus): StatusOption {
    const view = GRAPH_SESSION_STATUS_VIEWS[status];
    return { value: status, label: view.shortLabel, color: STATUS_BADGE_TONE_COLORS[view.tone], icon: view.icon };
}

@Component({
    selector: 'app-flow-session-status-filter-dropdown',
    imports: [CdkTrapFocus, ClickOutsideDirective, AppSvgIconComponent, MatTooltip],
    template: `
        <div
            class="status-filter-dropdown-custom"
            [class.open]="open"
            (appClickOutside)="closeDropdown()"
            (keydown.escape)="closeOnEscape($event)"
        >
            <button
                type="button"
                class="dropdown-toggle"
                data-test="session-status-filter-toggle"
                aria-haspopup="menu"
                [attr.aria-expanded]="open"
                matTooltip="Filter by status"
                (click)="toggleDropdown($event)"
            >
                <span class="selected-icons">
                    @if (selectedValues().length === 0) {
                        Status
                    } @else if (selectedValues().length === 1) {
                        {{ selectedOptions()[0].label }}
                    } @else {
                        Mixed ({{ selectedValues().length }})
                    }
                </span>
                <app-svg-icon
                    icon="menu"
                    size="16px"
                ></app-svg-icon>
            </button>

            @if (open) {
                <!-- Takes the focus when it opens and hands it back to the toggle when it closes. -->
                <ul
                    class="dropdown-menu"
                    role="menu"
                    cdkTrapFocus
                    [cdkTrapFocusAutoCapture]="true"
                >
                    @for (option of options; track option.value) {
                        <li role="none">
                            <button
                                type="button"
                                class="status-option"
                                [attr.data-test]="'session-status-filter-option-' + option.value"
                                role="menuitemcheckbox"
                                [class.selected]="selectedValues().includes(option.value)"
                                [attr.aria-checked]="selectedValues().includes(option.value)"
                                (click)="toggleStatus(option.value, $event)"
                            >
                                @if (option.color; as color) {
                                    <span
                                        class="status-mark"
                                        aria-hidden="true"
                                        [style.color]="color"
                                    >
                                        @if (option.icon; as icon) {
                                            <app-svg-icon
                                                [icon]="icon"
                                                size="14px"
                                            ></app-svg-icon>
                                        } @else {
                                            <span class="stop-square"></span>
                                        }
                                    </span>
                                }
                                <span>{{ option.label }}</span>
                                @if (selectedValues().includes(option.value)) {
                                    <span class="checkmark">&#10003;</span>
                                }
                            </button>
                        </li>
                    }
                </ul>
            }
        </div>
    `,
    styleUrls: ['./flow-session-status-filter-dropdown.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowSessionStatusFilterDropdownComponent {
    @Input() value: string[] = [];
    @Output() valueChange = new EventEmitter<string[]>();
    public open = false;

    public options: StatusOption[] = [
        { value: 'all', label: 'All', color: null, icon: null },
        statusOption(GraphSessionStatus.RUNNING),
        statusOption(GraphSessionStatus.ERROR),
        statusOption(GraphSessionStatus.ENDED),
        statusOption(GraphSessionStatus.WAITING_FOR_USER),
        statusOption(GraphSessionStatus.PENDING),
        statusOption(GraphSessionStatus.EXPIRED),
        statusOption(GraphSessionStatus.STOP),
    ];

    private _cdr: ChangeDetectorRef;
    public selectedValues = signal<string[]>([]);
    public selectedOptions = signal<StatusOption[]>([]);

    constructor(cdr: ChangeDetectorRef) {
        this._cdr = cdr;
    }

    ngOnChanges() {
        this.updateSelected();
    }

    updateSelected() {
        const vals = !this.value || this.value.length === 0 || this.value.includes('all') ? [] : this.value;
        this.selectedValues.set(vals);
        this.selectedOptions.set(this.options.filter((opt) => vals.includes(opt.value)));
        this._cdr.markForCheck();
    }

    public toggleDropdown(event: Event) {
        event.stopPropagation();
        this.open = !this.open;
        this._cdr.markForCheck();
    }

    /** Escape closes the open menu, and goes no further (it would close a dialog around it). */
    public closeOnEscape(event: Event): void {
        if (!this.open) return;
        event.stopPropagation();
        this.closeDropdown();
    }

    public closeDropdown() {
        this.open = false;
        this._cdr.markForCheck();
    }

    public toggleStatus(value: string, event: Event) {
        event.stopPropagation();
        let newValues = [...this.selectedValues()];
        if (value === 'all') {
            newValues = [];
            this.closeDropdown();
        } else {
            if (newValues.includes(value)) {
                newValues = newValues.filter((v) => v !== value);
            } else {
                newValues.push(value);
            }
        }
        this.valueChange.emit(newValues.length === 0 ? ['all'] : newValues);
    }
}
