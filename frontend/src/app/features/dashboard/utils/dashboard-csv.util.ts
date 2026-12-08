import { DASHBOARD_SESSION_STATUSES } from '../constants/dashboard-session-statuses';
import { DashboardCsvSection } from '../models/dashboard-export.model';
import { DashboardStats } from '../models/dashboard-stats.model';

export function sessionsByStatusSection(stats: DashboardStats | null): DashboardCsvSection {
    return {
        title: 'Sessions by status',
        header: ['Period', ...DASHBOARD_SESSION_STATUSES.map((status) => status.label), 'Total'],
        rows: (stats?.periods ?? []).map(({ period, by_status }) => {
            const counts = DASHBOARD_SESSION_STATUSES.map((status) => by_status[status.key]);
            return [period, ...counts, counts.reduce((sum, count) => sum + count, 0)];
        }),
    };
}

export function toUtcDateTime(value: string | null): string | null {
    return value && `${new Date(value).toISOString().slice(0, 16).replace('T', ' ')} UTC`;
}
