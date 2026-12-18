import { CommonModule } from '@angular/common';
import { Component, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';

import { AppSvgIconComponent } from '../../../../../../shared/components/app-svg-icon/app-svg-icon.component';

// Shared "N messages" drilldown chip. Used on any row that can collapse its inner
// steps into a nested drilldown view (subgraph start row, CDT/classification-decision-table
// start row, ...). Extracted from subgraph-start-message so the markup/CSS lives in one
// place instead of being duplicated per row type.
@Component({
    selector: 'app-view-nested-messages-button',
    imports: [MatTooltip, CommonModule, AppSvgIconComponent],
    template: `
        <button
            class="view-nested-button"
            type="button"
            (click)="onClick($event)"
            [class.show-nested-btn--open]="isOpen()"
            [attr.aria-expanded]="isOpen()"
            [matTooltip]="(isOpen() ? 'Hide ' : 'View ') + count() + ' nested messages'"
        >
            {{ count() }} messages
            <div
                class="play-nested-arrow"
                [class.play-nested-arrow--open]="isOpen()"
            >
                <app-svg-icon
                    icon="caret-right-filled"
                    size="1rem"
                />
            </div>
        </button>
    `,
    styles: [
        `
            /*
             * This component is a direct flex child of the row header (sibling of the
             * <h3> title) in both start-message and subgraph-start-message. The host
             * itself — not the inner button — must own the "push to the right edge"
             * margin, otherwise margin-left: auto on an inline child does nothing.
             */
            :host {
                display: inline-flex;
                align-items: center;
                margin-left: auto;
            }

            .view-nested-button {
                background-color: var(--message-accent-color, var(--color-nodes-flow-link));
                color: var(--graphite-900);
                height: var(--control-height-sm);
                border: 2px solid
                    color-mix(in srgb, var(--message-accent-color, var(--color-nodes-flow-link)) 40%, transparent);
                border-radius: var(--radius-sm);
                padding: 0.125rem 0.5rem;
                font-size: var(--text-body-medium-size);
                font-weight: var(--text-body-medium-weight);
                line-height: var(--text-body-medium-line-height);
                display: inline-flex;
                align-items: center;
                justify-content: center;
                gap: 0.5rem;
                white-space: nowrap;
                flex-shrink: 0;
                cursor: pointer;
                transition:
                    background-color 0.2s ease,
                    border-color 0.2s ease;
            }

            .view-nested-button:is(:hover, :focus-visible) {
                background-color: transparent;
                color: var(--message-accent-color, var(--color-nodes-flow-link));
                border-color: var(--message-accent-color, var(--color-nodes-flow-link));
            }

            .show-nested-btn--open {
                color: var(--message-accent-color, var(--color-nodes-flow-link));
                background-color: transparent;
            }

            .play-nested-arrow {
                margin-top: 2px;
                display: flex;
                align-items: center;
                justify-content: center;
                transform: rotate(0deg);
                transition: transform 0.2s ease;
            }

            .play-nested-arrow--open {
                transition:
                    transform 0.2s ease,
                    color 0.2s ease;
                transform: rotate(90deg);
            }
        `,
    ],
})
export class ViewNestedMessagesButtonComponent {
    readonly count = input<number>(0);
    readonly isOpen = input<boolean>(false);
    readonly clicked = output<void>();

    onClick(event: Event): void {
        event.stopPropagation();
        this.clicked.emit();
    }
}
