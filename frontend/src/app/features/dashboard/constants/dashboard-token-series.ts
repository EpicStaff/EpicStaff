import { DashboardTokenTotals } from '../models/dashboard-stats.model';

export const DASHBOARD_TOKEN_SERIES: {
    label: string;
    color: string;
    value: (tokens: DashboardTokenTotals) => number;
}[] = [
    { label: 'Prompt', color: '--color-token-prompt', value: (tokens) => tokens.prompt - tokens.cached },
    { label: 'Cached prompt', color: '--color-token-cached', value: (tokens) => tokens.cached },
    { label: 'Completion', color: '--color-token-completion', value: (tokens) => tokens.completion },
];
