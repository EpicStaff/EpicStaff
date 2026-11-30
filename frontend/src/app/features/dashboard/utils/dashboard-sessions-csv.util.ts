import { DASHBOARD_SESSION_STATUSES } from '../constants/dashboard-session-statuses';
import { sessionTriggerType } from '../constants/dashboard-session-triggers';
import { DashboardCsvSection } from '../models/dashboard-export.model';
import { DashboardStats } from '../models/dashboard-stats.model';
import { sessionsByStatusSection, toUtcDateTime } from './dashboard-csv.util';
import { DashboardRange, toIsoDate } from './dashboard-range.util';

export interface DashboardSessionsCsvData {
    stats: DashboardStats;
    range: DashboardRange;
    runTypeLabel: string;
    live: { now: number; pending: number; waiting: number };
    reportBuiltAt: string;
}

export function toSessionsCsv({
    stats,
    range,
    runTypeLabel,
    live,
    reportBuiltAt,
}: DashboardSessionsCsvData): DashboardCsvSection[] {
    const statusTotals = DASHBOARD_SESSION_STATUSES.map(({ key, label }) => ({
        label,
        count: stats.periods.reduce((sum, period) => sum + period.by_status[key], 0),
    }));
    const total = statusTotals.reduce((sum, status) => sum + status.count, 0);
    const runs = stats.flows.reduce((sum, flow) => sum + flow.runs, 0);
    const seconds = stats.flows.reduce((sum, flow) => sum + flow.avg_seconds * flow.runs, 0);

    const summary: DashboardCsvSection = {
        title: 'Summary',
        header: ['Metric', 'Value'],
        rows: [
            ['From', toIsoDate(range.from)],
            ['To', toIsoDate(range.to)],
            ['Run type', runTypeLabel],
            ['Total sessions', total],
            ...statusTotals.map(({ label, count }) => [label, count]),
            ['Avg duration (seconds)', runs ? Math.round((seconds / runs) * 10) / 10 : null],
            ['Live now', live.now],
            ['Pending', live.pending],
            ['Waiting for user', live.waiting],
            ['Report built at', toUtcDateTime(reportBuiltAt)],
        ],
    };

    const flows: DashboardCsvSection = {
        title: 'Duration per flow',
        header: ['Flow', 'Runs', 'Success %', 'Avg duration (seconds)', 'p95 (seconds, upper bound)'],
        rows: stats.flows.map((flow) => [
            flow.graph_name,
            flow.runs,
            flow.success_rate,
            flow.avg_seconds,
            flow.p95_seconds,
        ]),
    };

    const triggers: DashboardCsvSection = {
        title: 'Sessions by trigger',
        header: ['Trigger', 'Sessions', 'Share %'],
        rows: stats.triggers.map((trigger) => [
            sessionTriggerType(trigger.trigger_type).label,
            trigger.sessions,
            total ? Math.round((trigger.sessions / total) * 100) : 0,
        ]),
    };

    return [summary, sessionsByStatusSection(stats), flows, triggers];
}
