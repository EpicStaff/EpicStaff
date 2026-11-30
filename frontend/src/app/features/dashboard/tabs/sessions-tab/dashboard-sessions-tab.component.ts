import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { FetchErrorStateComponent, LoadingSpinnerComponent } from '@shared/components';
import { GraphSessionStatus } from '@shared/models';

import { TabButtonComponent } from '../../../../shared/components/tab-button/tab-button.component';
import { FirstReportStateComponent } from '../../components/first-report-state/first-report-state.component';
import { SessionsByStatusCardComponent } from '../../components/sessions-by-status-card/sessions-by-status-card.component';
import { DASHBOARD_RUN_TYPES } from '../../constants/dashboard-run-types';
import { DashboardRunType } from '../../models/dashboard-filters.model';
import { DashboardStats } from '../../models/dashboard-stats.model';
import { DashboardApiService } from '../../services/dashboard-api.service';
import { DashboardFiltersService } from '../../services/dashboard-filters.service';
import { DashboardReportService } from '../../services/dashboard-report.service';
import { toRange } from '../../utils/dashboard-range.util';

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

    protected readonly liveNow = computed(
        () =>
            (this.report()?.live_sessions ?? []).filter(
                (session) =>
                    session.status === GraphSessionStatus.RUNNING || session.status === GraphSessionStatus.PENDING
            ).length
    );

    protected reload(): void {
        this.reportResource.reload();
        this.stats.reload();
    }
}
