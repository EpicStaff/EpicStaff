import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { formatCostUsd, formatTokens } from '@shared/utils';

import { TabButtonComponent } from '../../../../shared/components/tab-button/tab-button.component';
import { DASHBOARD_TOKEN_SERIES } from '../../constants/dashboard-token-series';
import { DashboardChartSeries, DashboardChartType } from '../../models/dashboard-chart.model';
import { DashboardPeriodUnit } from '../../models/dashboard-filters.model';
import { DashboardStats } from '../../models/dashboard-stats.model';
import { formatPeriod } from '../../utils/dashboard-range.util';
import { DashboardChartComponent } from '../dashboard-chart/dashboard-chart.component';

type TokensMetric = 'tokens' | 'cost';

@Component({
    selector: 'app-tokens-over-time-card',
    imports: [DashboardChartComponent, TabButtonComponent],
    templateUrl: './tokens-over-time-card.component.html',
    styleUrls: ['./tokens-over-time-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TokensOverTimeCardComponent {
    readonly stats = input.required<DashboardStats>();
    readonly unit = input.required<DashboardPeriodUnit>();

    protected readonly metrics: { value: TokensMetric; label: string }[] = [
        { value: 'tokens', label: 'Tokens' },
        { value: 'cost', label: 'Cost' },
    ];
    protected readonly chartTypes: { type: DashboardChartType; label: string }[] = [
        { type: 'columns', label: 'Bars' },
        { type: 'lines', label: 'Lines' },
    ];
    protected readonly metric = signal<TokensMetric>('tokens');
    protected readonly chartType = signal<DashboardChartType>('columns');

    protected readonly labels = computed(() =>
        this.stats().periods.map(({ period }) => formatPeriod(period, this.unit()))
    );

    protected readonly series = computed<DashboardChartSeries[]>(() => {
        const periods = this.stats().periods;
        if (this.metric() === 'cost') {
            return [
                {
                    label: 'Cost',
                    color: '--color-token-cost',
                    values: periods.map(({ tokens }) => Number(tokens.cost_usd)),
                },
            ];
        }
        return DASHBOARD_TOKEN_SERIES.map(({ label, color, value }) => ({
            label,
            color,
            values: periods.map(({ tokens }) => value(tokens)),
        }));
    });

    protected readonly legend = computed(() => {
        const format = this.metric() === 'cost' ? formatCostUsd : formatTokens;
        return this.series().map((series) => ({
            ...series,
            total: format(series.values.reduce((sum, value) => sum + value, 0)),
        }));
    });
}
