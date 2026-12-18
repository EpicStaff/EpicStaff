import { Component, computed, input } from '@angular/core';

import { GraphSessionStatus } from '../../models';
import {
    GRAPH_SESSION_STATUS_VIEWS,
    GraphSessionStatusView,
    UNKNOWN_GRAPH_SESSION_STATUS_VIEW,
} from './graph-session-status-view.model';
import { StatusBadgeComponent } from './status-badge.component';

/**
 * A flow run's status as the shared status chip. In a run header it shows the full label, collapses to its icon when
 * the header narrows and pulses while running. `short` is the sessions table's form: the short label for a narrow
 * column, always whole, and still (a table of running rows would all blink).
 */
@Component({
    selector: 'app-graph-session-status-badge',
    imports: [StatusBadgeComponent],
    template: `
        @if (view(); as view) {
            <app-status-badge
                [label]="short() ? view.shortLabel : view.label"
                [tone]="view.tone"
                [icon]="view.icon"
                [collapseOnOverflow]="!short()"
            >
                @if (isStopped()) {
                    <span
                        class="stop-square status-badge-mark"
                        aria-hidden="true"
                    ></span>
                }
            </app-status-badge>
        }
    `,
    styles: `
        :host {
            display: inline-flex;
            flex-shrink: 0;
        }

        :host:empty {
            display: none;
        }

        :host(.is-pulsing) {
            animation: graph-session-status-pulse 1.5s infinite ease-in-out;
        }

        // Drawn in place of an icon, so it takes an icon's 14px box.
        .stop-square {
            flex-shrink: 0;
            width: 10px;
            height: 10px;
            margin: 2px;
            border-radius: 1px;
            background: currentColor;
        }

        @keyframes graph-session-status-pulse {
            0%,
            100% {
                opacity: 1;
            }
            50% {
                opacity: 0.7;
            }
        }
    `,
    host: {
        '[class.is-pulsing]': 'isPulsing()',
    },
})
export class GraphSessionStatusBadgeComponent {
    readonly status = input<GraphSessionStatus | null>(null);
    /** The sessions table's form: the short label, never collapsed, no pulse. */
    readonly short = input(false);

    protected readonly view = computed<GraphSessionStatusView | null>(() => {
        const status = this.status();
        return status ? (GRAPH_SESSION_STATUS_VIEWS[status] ?? UNKNOWN_GRAPH_SESSION_STATUS_VIEW) : null;
    });
    protected readonly isPulsing = computed(() => !this.short() && this.status() === GraphSessionStatus.RUNNING);
    protected readonly isStopped = computed(() => this.status() === GraphSessionStatus.STOP);
}
