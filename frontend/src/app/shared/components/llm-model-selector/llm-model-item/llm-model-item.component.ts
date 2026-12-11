import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { FullEmbeddingConfig, FullLLMConfig, FullRealtimeConfig } from '@shared/services';

import { TooltipOnOverflowDirective } from '../../../directives/tooltip-on-overflow.directive';
import { AppSvgIconComponent } from '../../app-svg-icon/app-svg-icon.component';

/** A config the model selector offers, of any of the kinds it can pick from. */
export type ModelSelectorConfig = FullLLMConfig | FullRealtimeConfig | FullEmbeddingConfig;

/**
 * The hint for a config that needs review: a heading line, then one line per reason.
 * Empty when it needs none; realtime configs carry no review state, so they never do.
 */
export function getConfigReviewText(config: ModelSelectorConfig): string {
    if (!('needs_review' in config) || !config.needs_review) return '';
    return ['Needs review:', ...config.review_reasons].join('\n');
}

@Component({
    selector: 'app-llm-model-item',
    imports: [MatTooltip, TooltipOnOverflowDirective, AppSvgIconComponent],
    template: `
        <button
            type="button"
            class="model-item"
            [class.selected]="isSelected()"
            [class.needs-review]="reviewText()"
            [attr.aria-pressed]="isSelected()"
            appTooltipOnOverflow=".model-text"
            [matTooltip]="modelName()"
            (click)="onSelect()"
        >
            <span class="model-text">
                <span class="model-name">{{ modelName() }}</span>
            </span>
            @if (config().custom_name) {
                <span class="custom-name">{{ config().custom_name }}</span>
            }
            @if (reviewText()) {
                <app-svg-icon
                    class="review-icon"
                    icon="alert-triangle"
                    size="16px"
                    matTooltipClass="multiline-tooltip"
                    [matTooltip]="reviewText()"
                />
                <!-- The icon's tooltip is mouse-only; this puts the state in the button's accessible name. -->
                <span class="visually-hidden">{{ reviewText() }}</span>
            }
        </button>
    `,
    styles: [
        `
            .model-item {
                display: flex;
                width: 100%;
                border: none;
                background: transparent;
                color: inherit;
                font-family: inherit;
                text-align: left;
                align-items: center;
                gap: 10px;
                height: 40px;
                flex-shrink: 0;
                padding: 0.25rem 1rem;
                cursor: pointer;
                border: 1px solid var(--color-divider-subtle);
                border-radius: 4px;
                background-color: var(--color-ks-line);
                transition:
                    border-color 0.15s ease,
                    background-color 0.15s ease;
            }

            /* No fill, the border only; before the hover rule, so hover still highlights it. */
            .model-item.needs-review {
                background-color: transparent;
            }

            .model-item:is(:hover, :focus-visible) {
                background-color: var(--color-ks-hover-row);
            }

            .model-item.selected {
                border-color: var(--accent-color);
            }

            .model-text {
                margin-right: auto;
                display: flex;
                flex-direction: row;
                align-items: center;
                gap: 6px;
                overflow: hidden;
                text-overflow: ellipsis;
                white-space: nowrap;
            }

            .model-name {
                font-size: 0.875rem;
                color: var(--color-text-primary);
            }

            .model-item.needs-review .model-name {
                color: var(--color-text-secondary);
            }

            .custom-name {
                min-width: 0;
                overflow: hidden;
                text-overflow: ellipsis;
                white-space: nowrap;
                font-size: 0.75rem;
                color: var(--color-text-secondary);
                opacity: 0.8;
            }

            .review-icon {
                color: var(--color-ks-status-warning);
            }
        `,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LlmModelItemComponent {
    readonly config = input.required<ModelSelectorConfig>();
    readonly isSelected = input<boolean>(false);

    readonly selected = output<ModelSelectorConfig>();

    protected readonly modelName = computed(() => this.config().modelDetails?.name || 'Unknown Model');
    protected readonly reviewText = computed(() => getConfigReviewText(this.config()));

    onSelect(): void {
        this.selected.emit(this.config());
    }
}
