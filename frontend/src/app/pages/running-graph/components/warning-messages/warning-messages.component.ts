import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { AppSvgIconComponent } from '@shared/components';

import { SessionWarningItem } from '../../models/warning-messages.model';

const UNREADABLE_WARNING_TEXT = 'A warning was reported without a description.';

@Component({
    selector: 'app-warning-messages',
    imports: [AppSvgIconComponent],
    template: `
        @if (warningTexts().length > 0) {
            <div class="session-message warning-container">
                <div
                    class="warning-header"
                    (click)="toggleExpand()"
                >
                    <div class="play-arrow">
                        <app-svg-icon
                            [icon]="isExpanded ? 'caret-down-filled' : 'caret-right-filled'"
                            size="1rem"
                        />
                    </div>
                    <div class="icon-container">
                        <app-svg-icon
                            icon="alert-circle"
                            size="1rem"
                        />
                    </div>
                    <h3>
                        <button
                            type="button"
                            class="message-toggle"
                            [attr.aria-expanded]="isExpanded"
                        >
                            Warnings
                        </button>
                    </h3>
                    <span class="warning-count">({{ warningTexts().length }})</span>
                </div>
                <div
                    class="collapsible-content grid-collapsible"
                    [class.expanded]="isExpanded"
                    [inert]="!isExpanded"
                >
                    <div class="warning-content">
                        @for (text of warningTexts(); track $index; let i = $index) {
                            <div class="warning-item">
                                <span class="warning-bullet">{{ i + 1 }}.</span>
                                <p class="warning-text">{{ text }}</p>
                            </div>
                        }
                    </div>
                </div>
            </div>
        }
    `,
    changeDetection: ChangeDetectionStrategy.Eager,
    styles: [
        `
            // The title is the button that folds the warnings; drawn as the plain title it was. The header row keeps
            // its own click, which this button's click reaches.
            .message-toggle {
                padding: 0;
                border: none;
                background: none;
                color: inherit;
                font: inherit;
                text-align: left;
                cursor: inherit;
            }

            .warning-container {
                background-color: var(--color-nodes-background);
                border-radius: 8px;
                padding: 1rem 1.25rem;
                box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
                border-left: 4px solid var(--color-warning);
                margin-bottom: 1rem;
            }

            .warning-header {
                display: flex;
                align-items: center;
                gap: 12px;
                cursor: pointer;
                user-select: none;
            }

            .play-arrow {
                display: flex;
                align-items: center;

                i {
                    color: var(--color-warning);
                    font-size: 1.1rem;
                    transition: transform 0.3s ease;
                }
            }

            .warning-count {
                color: var(--gray-400);
                font-size: var(--text-body-medium-size);
                font-weight: var(--text-body-medium-weight);
            }

            .collapsible-content {
                overflow: hidden;
            }

            .icon-container {
                width: 32px;
                height: 32px;
                border-radius: 50%;
                background-color: var(--color-warning);
                display: flex;
                align-items: center;
                justify-content: center;
                flex-shrink: 0;

                i {
                    color: var(--gray-900);
                    font-size: 1.1rem;
                }
            }

            h3 {
                color: var(--gray-100);
                font-size: 1rem;
                font-weight: 500;
                margin: 0;
            }

            .warning-content {
                display: flex;
                flex-direction: column;
                gap: 0.5rem;
                padding-left: 56px;
                margin-top: 0.75rem;
            }

            .warning-item {
                display: flex;
                gap: 8px;
                align-items: flex-start;
            }

            .warning-bullet {
                color: var(--color-warning);
                font-weight: var(--text-body-medium-weight);
                font-size: var(--text-body-medium-size);
                flex-shrink: 0;
            }

            .warning-text {
                color: var(--gray-300);
                font-size: 0.875rem;
                line-height: 1.5;
                margin: 0;
            }
        `,
    ],
})
export class WarningMessagesComponent {
    readonly messages = input<SessionWarningItem[] | null>(null);

    protected readonly warningTexts = computed(() => (this.messages() ?? []).map((message) => this.toText(message)));

    isExpanded = true;

    toggleExpand(): void {
        this.isExpanded = !this.isExpanded;
    }

    private toText(message: unknown): string {
        if (typeof message === 'string') {
            return message;
        }
        if (typeof message === 'object' && message !== null && 'reason' in message) {
            const reason = message.reason;
            if (typeof reason === 'string' && reason.trim() !== '') {
                return reason;
            }
        }
        return UNREADABLE_WARNING_TEXT;
    }
}
