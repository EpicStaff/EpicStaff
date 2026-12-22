import { Dialog } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { largeDialogShellConfig } from '@shared/components';

import { DashboardRunType } from '../../models/dashboard-filters.model';
import { DashboardFlowStats } from '../../models/dashboard-stats.model';
import { durationScale } from '../../utils/dashboard-duration.util';
import { DashboardRange } from '../../utils/dashboard-range.util';
import { FlowDurationBarComponent } from '../flow-duration-bar/flow-duration-bar.component';
import {
    FlowDurationDialogComponent,
    FlowDurationDialogData,
} from '../flow-duration-dialog/flow-duration-dialog.component';

@Component({
    selector: 'app-flow-duration-card',
    imports: [FlowDurationBarComponent, RouterLink],
    templateUrl: './flow-duration-card.component.html',
    styleUrls: ['./flow-duration-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowDurationCardComponent {
    readonly flows = input.required<DashboardFlowStats[]>();
    readonly count = input.required<number>();
    readonly range = input.required<DashboardRange>();
    readonly runType = input.required<DashboardRunType>();
    private readonly dialog = inject(Dialog);

    protected readonly scale = computed(() => durationScale(this.flows()));

    protected openAll(): void {
        this.dialog.open<void, FlowDurationDialogData>(
            FlowDurationDialogComponent,
            largeDialogShellConfig({
                data: { range: this.range(), runType: this.runType() },
            })
        );
    }
}
