import { Dialog } from '@angular/cdk/dialog';
import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { StatusBadgeComponent } from '@shared/components';
import { getRelativeTime } from '@shared/utils';

import { DASHBOARD_TRIGGER_TYPES } from '../../constants/dashboard-trigger-types';
import {
    DashboardActiveTrigger,
    DashboardTriggerType,
    DashboardWaitingSession,
} from '../../models/dashboard-report.model';
import { sumTriggerCounts } from '../../utils/dashboard-stats.util';
import { ActiveTriggersDialogComponent } from '../active-triggers-dialog/active-triggers-dialog.component';

const PREVIEW_ROWS = 7;

@Component({
    selector: 'app-active-triggers-card',
    imports: [DatePipe, RouterLink, StatusBadgeComponent],
    templateUrl: './active-triggers-card.component.html',
    styleUrls: ['./active-triggers-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActiveTriggersCardComponent {
    readonly triggers = input.required<DashboardActiveTrigger[]>();
    readonly counts = input.required<Record<DashboardTriggerType, number>>();
    readonly waitingSessions = input.required<DashboardWaitingSession[]>();
    private readonly dialog = inject(Dialog);
    protected readonly total = computed(() => sumTriggerCounts(this.counts()));

    protected readonly triggerTypes = DASHBOARD_TRIGGER_TYPES;
    protected readonly getRelativeTime = getRelativeTime;

    protected readonly previewWaitingSessions = computed(() => this.waitingSessions().slice(0, PREVIEW_ROWS));
    protected readonly previewTriggers = computed(() =>
        this.triggers().slice(0, PREVIEW_ROWS - this.previewWaitingSessions().length)
    );

    protected readonly summary = computed(() =>
        Object.values(DashboardTriggerType)
            .map((type) => `${DASHBOARD_TRIGGER_TYPES[type].label} ${this.counts()[type]}`)
            .join(' · ')
    );

    protected openAll(): void {
        this.dialog.open(ActiveTriggersDialogComponent, {
            width: 'calc(100vw - 2rem)',
            height: 'calc(100vh - 2rem)',
            maxWidth: '100vw',
        });
    }
}
