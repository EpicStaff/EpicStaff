import { AfterViewInit, ChangeDetectionStrategy, ChangeDetectorRef, Component, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { SystemOneConfigStorageService } from '@shared/services';
import { ICellEditorParams } from 'ag-grid-community';

import { PromptConfig } from '../../../../../core/models/classification-decision-table.model';
import { resolvePromptModelLabel } from '../../cdt-llm-label.util';
import { filterByQuery } from '../../cdt-search-filter.util';
import { BaseCellEditor } from '../shared/base-cell-editor';

interface LlmOption {
    id: number;
    label: string;
}

interface PromptIdEditorParams extends ICellEditorParams {
    prompts: Record<string, PromptConfig>;
    defaultLlmId: number | null;
    llmConfigs: LlmOption[];
    onNavigateToPrompts: () => void;
    onOpenPromptForEdit: (promptId: string) => void;
}

@Component({
    selector: 'app-prompt-id-cell-editor',
    imports: [FormsModule, MatTooltipModule, TooltipOnOverflowDirective],
    template: `
        <div
            class="prompt-editor-popup"
            (keydown)="onKeyDown($event)"
        >
            <!-- Search row: input + "+" button -->
            <div class="pe-search-row">
                <input
                    #searchInput
                    type="text"
                    class="pe-search-input"
                    [ngModel]="searchText"
                    (ngModelChange)="onSearchChange($event)"
                    placeholder="Search prompt..."
                    aria-label="Search prompt"
                    autofocus
                    (keydown.enter)="onEnter()"
                    (keydown.escape)="cancel()"
                />
                <button
                    class="pe-add-btn"
                    type="button"
                    aria-label="Navigate to Prompt Library"
                    matTooltip="Navigate to Prompt Library"
                    (click)="navigateToPrompts()"
                >
                    <i class="ti ti-plus"></i>
                </button>
            </div>

            <!-- Options list -->
            @if (filteredPrompts.length > 0) {
                <div class="pe-list">
                    @for (p of filteredPrompts; track p) {
                        <div
                            class="pe-item"
                            [class.pe-item-selected]="p.id === value"
                            (click)="selectPrompt(p.id)"
                        >
                            <div class="pe-item-left">
                                <!-- The row's action for the keyboard; its click reaches the row's handler. -->
                                <button
                                    type="button"
                                    class="pe-item-name"
                                    [attr.aria-pressed]="p.id === value"
                                    appTooltipOnOverflow
                                    [matTooltip]="p.id"
                                >
                                    {{ p.id }}
                                </button>
                                @if (p.config.result_variable) {
                                    <span class="pe-item-var">{{ p.config.result_variable }}</span>
                                }
                            </div>
                            <div class="pe-item-right">
                                <span class="pe-item-llm">{{ modelLabel(p.config) }}</span>
                                <button
                                    class="pe-item-open-btn"
                                    type="button"
                                    aria-label="Open in Prompt Library"
                                    matTooltip="Open in Prompt Library"
                                    (click)="openPromptForEdit(p.id, $event)"
                                >
                                    <i class="ti ti-arrow-up-right"></i>
                                </button>
                            </div>
                        </div>
                    }
                </div>
            }

            <!-- Empty state -->
            @if (filteredPrompts.length === 0) {
                <div class="pe-empty">
                    <span class="pe-empty-title">Prompt not found</span>
                    <span class="pe-empty-hint"
                        >You can enter a different name for the prompt or click "+" to create a new one</span
                    >
                </div>
            }

            <!-- Clear selection -->
            @if (value) {
                <button
                    type="button"
                    class="pe-clear"
                    (click)="clearSelection()"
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
            .prompt-editor-popup {
                width: 380px;
                background: #212325;
                border: 1px solid #2b2d30;
                border-radius: 4px;
                box-shadow: var(--shadow-raised);
                padding: 20px;
                display: flex;
                flex-direction: column;
                gap: 16px;
                overflow: clip;
            }
            /* Search row */
            .pe-search-row {
                display: flex;
                gap: 8px;
                align-items: flex-start;
            }
            .pe-search-input {
                flex: 1;
                height: var(--control-height-md);
                background: #2b2d30;
                color: var(--color-text-primary);
                border: 1px solid rgba(217, 217, 222, 0.16);
                border-radius: var(--radius-lg);
                padding: 0 16px;
                font-size: 0.875rem;
                line-height: 1.3;
                outline: none;
                box-sizing: border-box;
            }
            .pe-search-input::placeholder {
                color: rgba(217, 217, 222, 0.6);
            }
            .pe-search-input:focus {
                border-color: rgba(104, 95, 255, 0.5);
            }
            .pe-add-btn {
                width: var(--control-height-md);
                height: var(--control-height-md);
                flex-shrink: 0;
                background: var(--accent-color);
                border: none;
                border-radius: var(--radius-lg);
                color: #fff;
                font-size: 1.125rem;
                display: flex;
                align-items: center;
                justify-content: center;
                cursor: pointer;
                padding: 0;
                transition: opacity 0.15s;
            }
            .pe-add-btn:hover {
                opacity: 0.85;
            }
            /* Options list */
            .pe-list {
                display: flex;
                flex-direction: column;
                gap: 8px;
                max-height: 280px;
                overflow-y: auto;
            }
            .pe-item {
                height: var(--control-height-md);
                background: #2b2d30;
                border: 1px solid rgba(217, 217, 222, 0.16);
                border-radius: var(--radius-lg);
                padding: 0 8px 0 16px;
                display: flex;
                align-items: center;
                justify-content: space-between;
                cursor: pointer;
                flex-shrink: 0;
            }
            .pe-item-selected {
                border-color: rgba(104, 95, 255, 0.6);
                background: rgba(104, 95, 255, 0.12);
            }
            .pe-item-left {
                display: flex;
                flex-direction: column;
                min-width: 0;
                flex: 1;
                overflow: hidden;
            }
            .pe-item-name {
                min-width: 0;
                padding: 0;
                border: none;
                background: none;
                font-family: inherit;
                text-align: left;
                cursor: inherit;
                font-size: 0.875rem;
                line-height: 1.3;
                color: var(--color-text-primary);
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
            }
            .pe-item-var {
                font-size: 0.625rem;
                line-height: 1.3;
                color: rgba(217, 217, 222, 0.6);
                white-space: nowrap;
                overflow: hidden;
                text-overflow: ellipsis;
            }
            .pe-item-right {
                display: flex;
                align-items: center;
                gap: 8px;
                flex-shrink: 0;
                margin-left: 8px;
            }
            .pe-item-llm {
                font-size: 0.875rem;
                line-height: 1.3;
                color: rgba(217, 217, 222, 0.6);
                white-space: nowrap;
                max-width: 180px;
                overflow: hidden;
                text-overflow: ellipsis;
            }
            .pe-item-open-btn {
                display: none;
                align-items: center;
                justify-content: center;
                width: var(--control-height-sm);
                height: var(--control-height-sm);
                flex-shrink: 0;
                background: transparent;
                border: 1px solid var(--accent-color);
                border-radius: var(--radius-sm);
                box-shadow: none;
                cursor: pointer;
                padding: 0;
                color: var(--accent-color);
                font-size: 1rem;
            }
            .pe-item:is(:hover, :focus-within) .pe-item-open-btn {
                display: flex;
            }
            .pe-item-open-btn:is(:hover, :focus-visible) {
                background: rgba(104, 95, 255, 0.08);
            }
            /* Empty state */
            .pe-empty {
                display: flex;
                flex-direction: column;
                align-items: center;
                gap: 8px;
                padding: 24px 0;
                text-align: center;
            }
            .pe-empty-title {
                font-size: 0.875rem;
                line-height: 1.3;
                color: var(--color-text-primary);
            }
            .pe-empty-hint {
                font-size: 0.75rem;
                line-height: 1.3;
                color: rgba(217, 217, 222, 0.6);
                max-width: 300px;
            }
            /* Clear */
            .pe-clear {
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
            .pe-clear:hover {
                background: rgba(104, 95, 255, 0.08);
            }
        `,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PromptIdCellEditorComponent extends BaseCellEditor<PromptIdEditorParams> implements AfterViewInit {
    private cdr = inject(ChangeDetectorRef);
    private readonly systemOneConfigs = inject(SystemOneConfigStorageService);

    public value: string = '';
    public searchText: string = '';
    public llmOptions: LlmOption[] = [];

    private allPrompts: { id: string; config: PromptConfig }[] = [];
    public filteredPrompts: { id: string; config: PromptConfig }[] = [];

    override agInit(params: PromptIdEditorParams): void {
        super.agInit(params);
        this.value = params.value || '';
        this.searchText = '';

        const prompts = params.prompts || {};
        this.allPrompts = Object.entries(prompts).map(([id, config]) => ({ id, config }));
        this.llmOptions = params.llmConfigs || [];
        this.filterPrompts();
    }

    ngAfterViewInit(): void {
        // Focus handled by autofocus on the search input
    }

    getValue(): string | null {
        return this.value || null;
    }

    getPopupPosition(): 'over' | 'under' | undefined {
        return 'under';
    }

    selectPrompt(id: string): void {
        this.value = id;
        this.params.stopEditing(false);
    }

    clearSelection(): void {
        this.value = '';
        this.params.stopEditing(false);
    }

    navigateToPrompts(): void {
        this.params.onNavigateToPrompts?.();
        this.params.stopEditing(true);
    }

    openPromptForEdit(promptId: string, event: MouseEvent): void {
        event.stopPropagation();
        this.params.onOpenPromptForEdit?.(promptId);
        this.params.stopEditing(true);
    }

    onEnter(): void {
        const search = this.searchText.trim();
        const match = this.allPrompts.find((p) => p.id === search);
        if (match) {
            this.selectPrompt(match.id);
        } else if (this.filteredPrompts.length === 1) {
            this.selectPrompt(this.filteredPrompts[0].id);
        }
    }

    cancel(): void {
        this.params.stopEditing(true);
    }

    onKeyDown(event: KeyboardEvent): void {
        event.stopPropagation();
    }

    filterPrompts(): void {
        const q = (this.searchText || '').trim();
        this.filteredPrompts = filterByQuery(this.allPrompts, q, (p) => p.id);
    }

    onSearchChange(value: string): void {
        this.searchText = value;
        this.filterPrompts();
        this.cdr.markForCheck();
    }

    modelLabel(config: PromptConfig): string {
        return resolvePromptModelLabel(config, this.llmOptions, this.systemOneConfigs.configs());
    }
}
