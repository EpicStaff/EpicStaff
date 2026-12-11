import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { sessionTriggerType } from '../../constants/dashboard-session-triggers';
import { DashboardTriggerStats } from '../../models/dashboard-stats.model';

@Component({
    selector: 'app-trigger-sessions-card',
    templateUrl: './trigger-sessions-card.component.html',
    styleUrls: ['./trigger-sessions-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TriggerSessionsCardComponent {
    readonly triggers = input.required<DashboardTriggerStats[]>();

    protected readonly total = computed(() => this.triggers().reduce((sum, trigger) => sum + trigger.sessions, 0));
    protected readonly max = computed(() => Math.max(1, ...this.triggers().map((trigger) => trigger.sessions)));

    protected readonly triggerType = sessionTriggerType;

    protected share(sessions: number): number {
        return this.total() ? Math.round((sessions / this.total()) * 100) : 0;
    }
}
