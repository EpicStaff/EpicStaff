import { Dialog } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';

import { DashboardFlowStats } from '../../models/dashboard-stats.model';
import { durationScale, formatDuration } from '../../utils/dashboard-duration.util';
import { FlowDurationBarComponent } from '../flow-duration-bar/flow-duration-bar.component';
import {
    FlowDurationDialogComponent,
    FlowDurationDialogData,
} from '../flow-duration-dialog/flow-duration-dialog.component';

const PREVIEW_ROWS = 8;

@Component({
    selector: 'app-flow-duration-card',
    imports: [FlowDurationBarComponent],
    templateUrl: './flow-duration-card.component.html',
    styleUrls: ['./flow-duration-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowDurationCardComponent {
    readonly flows = input.required<DashboardFlowStats[]>();
    private readonly dialog = inject(Dialog);

    protected readonly previewRows = PREVIEW_ROWS;
    protected readonly previewFlows = computed(() => this.flows().slice(0, PREVIEW_ROWS));
    protected readonly scale = computed(() => durationScale(this.flows()));
    protected readonly formatDuration = formatDuration;

    protected openAll(): void {
        this.dialog.open<void, FlowDurationDialogData>(FlowDurationDialogComponent, {
            width: 'calc(100vw - 2rem)',
            height: 'calc(100vh - 2rem)',
            maxWidth: '100vw',
            data: { flows: this.flows() },
        });
    }
}
