import { DashboardFlowStats } from '../models/dashboard-stats.model';

const UNITS: [string, number][] = [
    ['d', 86400],
    ['h', 3600],
    ['m', 60],
    ['s', 1],
];

export function formatDuration(totalSeconds: number): string {
    let rest = Math.round(totalSeconds);
    if (rest === 0) return '0s';
    const parts: string[] = [];
    for (const [unit, size] of UNITS) {
        const amount = Math.floor(rest / size);
        rest %= size;
        if (amount) parts.push(`${amount}${unit}`);
        if (parts.length === 2) break;
    }
    return parts.join(' ');
}

export function durationScale(flows: DashboardFlowStats[]): number {
    return Math.max(1, ...flows.map((flow) => Math.max(flow.avg_seconds, flow.p95_seconds)));
}
