import { DashboardRange } from '../utils/dashboard-range.util';
import { DashboardRunType } from './dashboard-filters.model';

export interface DashboardStatusCounts {
    end: number;
    error: number;
    stop: number;
    expired: number;
}

export interface DashboardTokenTotals {
    prompt: number;
    completion: number;
    cached: number;
    total: number;
    cost_usd: string;
    unknown_cost_count: number;
}

export interface DashboardStatsPeriod {
    period: string;
    by_status: DashboardStatusCounts;
    tokens: DashboardTokenTotals;
}

export interface DashboardFlowStats {
    graph_id: number;
    graph_name: string;
    runs: number;
    success_rate: number;
    avg_seconds: number;
    p95_seconds: number;
    tokens: DashboardTokenTotals;
}

export interface DashboardTriggerStats {
    trigger_type: string;
    sessions: number;
}

export interface DashboardSourceStats {
    source_kind: string;
    source_ref: string;
    source_name: string;
    sessions: number;
    tokens: DashboardTokenTotals;
}

export interface DashboardStats {
    periods: DashboardStatsPeriod[];
    flows: DashboardFlowStats[];
    flow_count: number;
    avg_seconds: number;
    triggers: DashboardTriggerStats[];
}

export interface DashboardFlowsQuery {
    range: DashboardRange;
    runType: DashboardRunType;
    ordering: string;
    graphIds: number[];
    source?: { kind: string; ref: string };
    limit: number;
    offset: number;
}

export interface DashboardFlowsPage {
    count: number;
    results: DashboardFlowStats[];
    flows: { graph_id: number; graph_name: string }[];
    max_avg_seconds: number;
}

export interface DashboardSourcesQuery {
    range: DashboardRange;
    ordering: string;
    sourceKinds: string[];
    graphIds?: number[];
    limit: number;
    offset: number;
}

export interface DashboardSourcesPage {
    count: number;
    results: DashboardSourceStats[];
}
