import { ChangeDetectionStrategy, Component } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { ICellEditorAngularComp } from 'ag-grid-angular';
import { ICellEditorParams } from 'ag-grid-community';

interface NextNodeOption {
    value: string;
    label: string;
}

interface NextNodeEditorParams extends ICellEditorParams {
    nodes: NextNodeOption[];
}

@Component({
    selector: 'app-next-node-editor',
    imports: [TooltipOnOverflowDirective, MatTooltip],
    template: `
        <!-- Tab moves between the list's own buttons: the grid would take it to the next cell. -->
        <div
            class="next-node-editor-popup"
            (keydown.tab)="$event.stopPropagation()"
            (keydown.shift.tab)="$event.stopPropagation()"
        >
            @if (options.length > 0) {
                <div class="nne-list">
                    @for (option of options; track option.value) {
                        <button
                            type="button"
                            class="nne-item"
                            [class.nne-item-selected]="option.value === value"
                            [attr.aria-pressed]="option.value === value"
                            appTooltipOnOverflow
                            [matTooltip]="option.label"
                            (click)="select(option.value)"
                        >
                            {{ option.label }}
                        </button>
                    }
                </div>
            } @else {
                <div class="nne-empty">No other nodes available</div>
            }
            @if (value) {
                <button
                    type="button"
                    class="nne-clear"
                    (click)="select('')"
                >
                    Clear
                </button>
            }
        </div>
    `,
    styles: [
        `
            :host {
                display: block;
                position: absolute;
            }
            .next-node-editor-popup {
                width: 200px;
                background: #212325;
                border: 1px solid #2b2d30;
                border-radius: 4px;
                box-shadow: var(--shadow-raised);
                padding: 12px;
                display: flex;
                flex-direction: column;
                gap: 8px;
            }
            .nne-list {
                display: flex;
                flex-direction: column;
                gap: 6px;
                max-height: 280px;
                overflow-y: auto;
            }
            .nne-item {
                height: var(--control-height-md);
                background: #2b2d30;
                border: 1px solid rgba(217, 217, 222, 0.16);
                border-radius: var(--radius-lg);
                padding: 0 12px;
                display: flex;
                align-items: center;
                width: 100%;
                font-family: inherit;
                text-align: left;
                cursor: pointer;
                flex-shrink: 0;
                font-size: 0.875rem;
                color: var(--color-text-primary);
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
            }
            .nne-item:is(:hover, :focus-visible) {
                border-color: rgba(104, 95, 255, 0.4);
            }
            .nne-item-selected {
                border-color: rgba(104, 95, 255, 0.6);
                background: rgba(104, 95, 255, 0.12);
            }
            .nne-empty {
                padding: 12px 0;
                text-align: center;
                font-size: 0.8125rem;
                color: rgba(217, 217, 222, 0.6);
            }
            .nne-clear {
                display: inline-flex;
                align-items: center;
                justify-content: center;
                align-self: flex-start;
                padding: 0 16px;
                height: var(--control-height-md);
                background: transparent;
                border: 1px solid var(--accent-color);
                border-radius: var(--radius-lg);
                color: var(--accent-color);
                font-size: var(--text-body-size);
                font-weight: var(--text-body-weight);
                line-height: 1;
                cursor: pointer;
                box-shadow: none;
                transition: background 0.15s;
                box-sizing: border-box;
            }
            .nne-clear:hover {
                background: rgba(104, 95, 255, 0.08);
            }
        `,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NextNodeEditorComponent implements ICellEditorAngularComp {
    private params!: NextNodeEditorParams;

    public value = '';
    public options: NextNodeOption[] = [];

    agInit(params: NextNodeEditorParams): void {
        this.params = params;
        this.value = params.value ?? '';
        this.options = params.nodes ?? [];
    }

    getValue(): string {
        return this.value;
    }

    isPopup(): boolean {
        return true;
    }

    getPopupPosition(): 'under' {
        return 'under';
    }

    select(value: string): void {
        this.value = value;
        this.params.stopEditing(false);
    }
}
