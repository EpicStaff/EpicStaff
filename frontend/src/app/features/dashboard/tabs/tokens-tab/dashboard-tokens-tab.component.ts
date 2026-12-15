import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { FetchErrorStateComponent, LoadingSpinnerComponent } from '@shared/components';
import { formatCostUsd, formatTokens } from '@shared/utils';
import { forkJoin, map } from 'rxjs';

import { FirstReportStateComponent } from '../../components/first-report-state/first-report-state.component';
import { KnowledgeUsageCardComponent } from '../../components/knowledge-usage-card/knowledge-usage-card.component';
import { KpiCardComponent } from '../../components/kpi-card/kpi-card.component';
import { KpiDeltaComponent } from '../../components/kpi-delta/kpi-delta.component';
import { TokenUsageCardComponent } from '../../components/token-usage-card/token-usage-card.component';
import { TokensOverTimeCardComponent } from '../../components/tokens-over-time-card/tokens-over-time-card.component';
import { DashboardTab } from '../../constants/dashboard-tabs';
import { DashboardRunType } from '../../models/dashboard-filters.model';
import { DashboardApiService } from '../../services/dashboard-api.service';
import { DashboardCardColumnsService } from '../../services/dashboard-card-columns.service';
import { DashboardExportService } from '../../services/dashboard-export.service';
import { DashboardFiltersService } from '../../services/dashboard-filters.service';
import { DashboardReportService } from '../../services/dashboard-report.service';
import { DashboardStatsService } from '../../services/dashboard-stats.service';
import { previousPeriodLabel } from '../../utils/dashboard-range.util';
import { flowUsageRow, sourceUsageRow, sumTokens } from '../../utils/dashboard-token-usage.util';
import { toTokensCsv } from '../../utils/dashboard-tokens-csv.util';

const PREVIEW_ROWS = 6;
const PREVIEW_PAGE = { ordering: '-total', limit: PREVIEW_ROWS, offset: 0 };

@Component({
    selector: 'app-dashboard-tokens-tab',
    templateUrl: './dashboard-tokens-tab.component.html',
    styleUrls: ['./dashboard-tokens-tab.component.scss'],
    imports: [
        FetchErrorStateComponent,
        LoadingSpinnerComponent,
        FirstReportStateComponent,
        KpiCardComponent,
        KpiDeltaComponent,
        TokensOverTimeCardComponent,
        TokenUsageCardComponent,
        KnowledgeUsageCardComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardTokensTabComponent {
    private readonly api = inject(DashboardApiService);
    private readonly filtersService = inject(DashboardFiltersService);
    private readonly reportService = inject(DashboardReportService);
    private readonly cardColumns = inject(DashboardCardColumnsService);

    protected readonly reportResource = this.reportService.resource;
    protected readonly report = this.reportService.report;
    protected readonly stats = inject(DashboardStatsService).resource;
    protected readonly filters = this.filtersService.filters;

    protected readonly usage = rxResource({
        params: () => ({ range: this.filters(), refresh: this.filtersService.refreshCount() }),
        stream: ({ params: { range } }) =>
            forkJoin({
                flows: this.api.getFlows({ range, runType: DashboardRunType.All, graphIds: [], ...PREVIEW_PAGE }),
                sources: this.api.getSources({ range, sourceKinds: [], ...PREVIEW_PAGE }),
            }).pipe(
                map(({ flows, sources }) => ({
                    flows: { count: flows.count, rows: flows.results.map(flowUsageRow) },
                    sources: { count: sources.count, rows: sources.results.map(sourceUsageRow) },
                }))
            ),
    });

    protected readonly kpis = computed(() => {
        if (!this.stats.hasValue()) return null;
        const current = sumTokens(this.stats.value().current);
        const previous = sumTokens(this.stats.value().previous);
        return {
            current,
            previous,
            total: formatTokens(current.total),
            prompt: formatTokens(current.prompt),
            completion: formatTokens(current.completion),
            cachedShare: current.prompt ? ((current.cached / current.prompt) * 100).toFixed(0) : '0',
            cost: formatCostUsd(current.cost),
            perSession: current.sessions ? formatTokens(current.total / current.sessions) : '—',
        };
    });

    protected readonly previousLabel = computed(() => previousPeriodLabel(this.filters()));

    private readonly csvSections = computed(() => {
        const report = this.report();
        if (!report || !this.stats.hasValue() || !this.usage.hasValue()) return [];
        return toTokensCsv({
            stats: this.stats.value().current,
            range: this.filters(),
            flows: this.usage.value().flows.rows,
            sources: this.usage.value().sources.rows,
            flowColumns: this.cardColumns.columns().flow,
            sourceColumns: this.cardColumns.columns().source,
            periodTotal: this.kpis()?.current.total ?? 0,
            knowledge: report.knowledge_usage,
        });
    });

    constructor() {
        inject(DashboardExportService).register(
            { name: DashboardTab.Tokens, sections: this.csvSections },
            inject(DestroyRef)
        );
    }

    protected reload(): void {
        this.reportResource.reload();
        this.stats.reload();
        this.usage.reload();
    }
}
