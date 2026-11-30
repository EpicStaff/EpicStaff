import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { formatDuration } from '../../utils/dashboard-duration.util';

@Component({
    selector: 'app-flow-duration-bar',
    template: `
        <span class="flow-duration-bar__track">
            <span
                class="flow-duration-bar__avg"
                [style.width.%]="(avgSeconds() / scale()) * 100"
            ></span>
            <span
                class="flow-duration-bar__p95"
                [style.left.%]="(p95Seconds() / scale()) * 100"
            ></span>
        </span>
        <span class="flow-duration-bar__value">{{ label() }}</span>
    `,
    styles: `
        :host {
            display: flex;
            align-items: center;
            gap: 8px;
            min-width: 160px;
        }
        .flow-duration-bar__track {
            position: relative;
            flex: 1;
            height: 8px;
            border-radius: 4px;
            background: var(--color-table-border);
        }
        .flow-duration-bar__avg {
            position: absolute;
            top: 0;
            bottom: 0;
            left: 0;
            border-radius: 4px;
            background: var(--accent-color);
        }
        .flow-duration-bar__p95 {
            position: absolute;
            top: -3px;
            width: 2px;
            height: 14px;
            margin-left: -1px;
            border-radius: 1px;
            background: var(--color-text-primary);
        }
        .flow-duration-bar__value {
            width: 56px;
            text-align: right;
        }
    `,
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowDurationBarComponent {
    readonly avgSeconds = input.required<number>();
    readonly p95Seconds = input.required<number>();
    readonly scale = input.required<number>();

    protected readonly label = computed(() => formatDuration(this.avgSeconds()));
}
