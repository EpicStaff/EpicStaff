import { sessionTriggerType } from '../constants/dashboard-session-triggers';
import { DASHBOARD_SOURCE_KINDS } from '../constants/dashboard-source-kinds';
import {
    DashboardFlowStats,
    DashboardSourceStats,
    DashboardStats,
    DashboardTokenTotals,
} from '../models/dashboard-stats.model';

export interface DashboardTokenUsageRow {
    id: string;
    graphId?: number;
    source?: { kind: string; ref: string };
    name: string;
    icon: string;
    kind: string;
    sessions: number;
    tokens: DashboardTokenTotals;
}

export interface DashboardTokenSums {
    prompt: number;
    completion: number;
    cached: number;
    total: number;
    cost: number;
    unknownCost: number;
    sessions: number;
}

export function flowUsageRow(flow: DashboardFlowStats): DashboardTokenUsageRow {
    return {
        id: String(flow.graph_id),
        graphId: flow.graph_id,
        name: flow.graph_name,
        icon: 'ti-share',
        kind: 'Flow',
        sessions: flow.runs,
        tokens: flow.tokens,
    };
}

export function sourceUsageRow(source: DashboardSourceStats): DashboardTokenUsageRow {
    const kind = DASHBOARD_SOURCE_KINDS[source.source_kind] ?? DASHBOARD_SOURCE_KINDS['unknown'];
    const trigger = source.source_kind === 'trigger' ? sessionTriggerType(source.source_ref) : null;
    return {
        id: `${source.source_kind}-${source.source_ref}`,
        source: { kind: source.source_kind, ref: source.source_ref },
        name: trigger?.label ?? (source.source_name || source.source_ref || kind.label),
        icon: trigger?.icon ?? kind.icon,
        kind: kind.label,
        sessions: source.sessions,
        tokens: source.tokens,
    };
}

export function sumTokens({ periods }: DashboardStats): DashboardTokenSums {
    return periods.reduce(
        (sums, { by_status, tokens }) => ({
            prompt: sums.prompt + tokens.prompt,
            completion: sums.completion + tokens.completion,
            cached: sums.cached + tokens.cached,
            total: sums.total + tokens.total,
            cost: sums.cost + Number(tokens.cost_usd),
            unknownCost: sums.unknownCost + tokens.unknown_cost_count,
            sessions: sums.sessions + by_status.end + by_status.error + by_status.stop + by_status.expired,
        }),
        { prompt: 0, completion: 0, cached: 0, total: 0, cost: 0, unknownCost: 0, sessions: 0 }
    );
}
