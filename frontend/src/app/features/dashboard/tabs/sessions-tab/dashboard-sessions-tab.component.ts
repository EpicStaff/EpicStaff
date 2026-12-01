import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { FetchErrorStateComponent, LoadingSpinnerComponent } from '@shared/components';
import { GraphSessionStatus } from '@shared/models';

import { TabButtonComponent } from '../../../../shared/components/tab-button/tab-button.component';
import { FirstReportStateComponent } from '../../components/first-report-state/first-report-state.component';
import { FlowDurationCardComponent } from '../../components/flow-duration-card/flow-duration-card.component';
import { KpiCardComponent } from '../../components/kpi-card/kpi-card.component';
import { SessionsByStatusCardComponent } from '../../components/sessions-by-status-card/sessions-by-status-card.component';
import { TriggerSessionsCardComponent } from '../../components/trigger-sessions-card/trigger-sessions-card.component';
import { DASHBOARD_RUN_TYPES } from '../../constants/dashboard-run-types';
import { DASHBOARD_SESSION_STATUSES } from '../../constants/dashboard-session-statuses';
import { DashboardTab } from '../../constants/dashboard-tabs';
import { DashboardRunType } from '../../models/dashboard-filters.model';
import { DashboardStats, DashboardStatusCounts } from '../../models/dashboard-stats.model';
import { DashboardApiService } from '../../services/dashboard-api.service';
import { DashboardExportService } from '../../services/dashboard-export.service';
import { DashboardFiltersService } from '../../services/dashboard-filters.service';
import { DashboardReportService } from '../../services/dashboard-report.service';
import { formatDuration } from '../../utils/dashboard-duration.util';
import { toRange } from '../../utils/dashboard-range.util';
import { toSessionsCsv } from '../../utils/dashboard-sessions-csv.util';

@Component({
    selector: 'app-dashboard-sessions-tab',
    templateUrl: './dashboard-sessions-tab.component.html',
    styleUrls: ['./dashboard-sessions-tab.component.scss'],
    imports: [
        FetchErrorStateComponent,
        LoadingSpinnerComponent,
        FirstReportStateComponent,
        SessionsByStatusCardComponent,
        TabButtonComponent,
        KpiCardComponent,
        FlowDurationCardComponent,
        TriggerSessionsCardComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardSessionsTabComponent {
    private readonly api = inject(DashboardApiService);
    private readonly filtersService = inject(DashboardFiltersService);
    private readonly reportService = inject(DashboardReportService);

    protected readonly reportResource = this.reportService.resource;
    protected readonly report = this.reportService.report;
    protected readonly filters = this.filtersService.filters;

    protected readonly runTypes = DASHBOARD_RUN_TYPES;
    protected readonly runType = signal(DashboardRunType.All);

    protected readonly stats = rxResource({
        params: () => ({
            filters: this.filters(),
            runType: this.runType(),
            refresh: this.filtersService.refreshCount(),
        }),
        stream: ({ params: { filters, runType } }) =>
            this.api.getStats<DashboardStats>(toRange(filters), filters.unit, runType),
    });

    protected readonly live = computed(() => {
        const sessions = this.report()?.live_sessions ?? [];
        const count = (status: GraphSessionStatus) => sessions.filter((session) => session.status === status).length;
        const pending = count(GraphSessionStatus.PENDING);
        return {
            now: count(GraphSessionStatus.RUNNING) + pending,
            pending,
            waiting: count(GraphSessionStatus.WAITING_FOR_USER),
        };
    });

    protected readonly kpis = computed(() => {
        if (!this.stats.hasValue()) return null;
        const { periods, flows } = this.stats.value();
        const byStatus: DashboardStatusCounts = { end: 0, error: 0, stop: 0, expired: 0 };
        for (const period of periods) {
            for (const { key } of DASHBOARD_SESSION_STATUSES) byStatus[key] += period.by_status[key];
        }
        const total = Object.values(byStatus).reduce((sum, count) => sum + count, 0);
        const runs = flows.reduce((sum, flow) => sum + flow.runs, 0);
        const seconds = flows.reduce((sum, flow) => sum + flow.avg_seconds * flow.runs, 0);
        const share = (count: number) => (total ? ((count / total) * 100).toFixed(1) : '0');
        return {
            total,
            completed: byStatus.end,
            completedShare: share(byStatus.end),
            errors: byStatus.error,
            errorShare: share(byStatus.error),
            avgDuration: runs ? formatDuration(seconds / runs) : '—',
            flowCount: flows.length,
        };
    });

    protected readonly runTypeLabel = computed(
        () => DASHBOARD_RUN_TYPES.find((item) => item.type === this.runType())!.label
    );

    private readonly csvSections = computed(() => {
        const report = this.report();
        if (!report || !this.stats.hasValue()) return [];
        return toSessionsCsv({
            stats: this.stats.value(),
            range: toRange(this.filters()),
            runTypeLabel: this.runTypeLabel(),
            live: this.live(),
            reportBuiltAt: report.built_at,
        });
    });

    constructor() {
        inject(DashboardExportService).register(
            { name: DashboardTab.Sessions, sections: this.csvSections },
            inject(DestroyRef)
        );
    }

    protected reload(): void {
        this.reportResource.reload();
        this.stats.reload();
    }
}
