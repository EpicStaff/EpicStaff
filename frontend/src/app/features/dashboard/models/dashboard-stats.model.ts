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
    triggers: DashboardTriggerStats[];
    sources: DashboardSourceStats[];
}
