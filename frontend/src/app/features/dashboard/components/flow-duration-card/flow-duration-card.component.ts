import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { DashboardFlowStats } from '../../models/dashboard-stats.model';
import { formatDuration } from '../../utils/dashboard-duration.util';

@Component({
    selector: 'app-flow-duration-card',
    templateUrl: './flow-duration-card.component.html',
    styleUrls: ['./flow-duration-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowDurationCardComponent {
    readonly flows = input.required<DashboardFlowStats[]>();
    protected readonly formatDuration = formatDuration;
    protected readonly scale = computed(() =>
        Math.max(1, ...this.flows().map((flow) => Math.max(flow.avg_seconds, flow.p95_seconds)))
    );
}
