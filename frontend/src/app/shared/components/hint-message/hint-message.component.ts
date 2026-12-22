import { Component, input } from '@angular/core';

/** `hint` (the default): an accent callout for a tip. `warning`: what the user should know before going on. */
export type HintMessageTone = 'hint' | 'warning';
/** `md` (the default): a callout under a form field. `sm`: one 28px line of small text, for a status in tight space.
 *  `xs`: small text with no minimum height, for a notice inside a fixed-height table row. */
export type HintMessageSize = 'md' | 'sm' | 'xs';

/** Small colored callout for a short inline hint under a form field. Content is projected
 *  so callers can still bold part of the message (e.g. `<strong>Secrets tab</strong>`). */
@Component({
    selector: 'app-hint-message',
    template: `
        <div
            class="hint-message"
            [class.hint-message--warning]="tone() === 'warning'"
            [class.hint-message--sm]="size() === 'sm'"
            [class.hint-message--xs]="size() === 'xs'"
        >
            <ng-content />
        </div>
    `,
    styles: [
        `
            // The space above sits on the host, so a caller can override it with a plain rule.
            :host {
                display: block;
                margin-top: 0.5rem;
            }

            .hint-message {
                padding: 8px 12px;
                border-left: 3px solid var(--accent-color);
                border-radius: 4px;
                background: var(--color-ghost-btn-hover);
                font-weight: var(--text-body-weight);
                font-size: var(--text-body-size);
                line-height: var(--text-body-line-height);
                color: var(--accent-color);

                strong {
                    font-weight: 700;
                }
            }

            // As the other warning callouts: a warning on a yellow background is written in yellow too.
            .hint-message--warning {
                border-left-color: var(--color-warning);
                background: var(--color-warning-background);
                color: var(--color-warning);
            }

            // At least 28px: one line of small text, centred; a longer message still wraps.
            .hint-message--sm {
                display: flex;
                align-items: center;
                min-height: 28px;
                padding: 4px 12px;
                box-sizing: border-box;
                font-weight: var(--text-body-small-weight);
                font-size: var(--text-body-small-size);
                line-height: var(--text-body-small-line-height);
            }

            // Small text with a thin padding, so the callout fits under a name in a fixed-height row.
            .hint-message--xs {
                padding: 2px 8px;
                font-weight: var(--text-body-small-weight);
                font-size: var(--text-body-small-size);
                line-height: var(--text-body-small-line-height);
            }
        `,
    ],
})
export class HintMessageComponent {
    readonly tone = input<HintMessageTone>('hint');
    readonly size = input<HintMessageSize>('md');
}
