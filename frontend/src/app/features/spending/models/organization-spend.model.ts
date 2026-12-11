export type SpendPeriod = 'day' | 'week' | 'month' | 'year';

/** `none`: no limit · `ok`: under 80% · `warning`: 80% or more · `reached`: at or above the limit. */
export type SpendState = 'none' | 'ok' | 'warning' | 'reached';

/** USD with 2 decimal places per period; null means no limit. */
export type SpendLimits = Record<SpendPeriod, string | null>;

export interface SpendPeriodSummary {
    period: SpendPeriod;
    starts_at: string;
    resets_at: string;
    /** USD with 6 decimal places. */
    spent_usd: string;
    limit_usd: string | null;
    used_fraction: number | null;
    state: SpendState;
}

/** GET / PATCH /api/admin/organizations/spend/ for the active organization. */
export interface OrganizationSpend {
    limits: SpendLimits;
    /** Always day, week, month and year, in that order. */
    periods: SpendPeriodSummary[];
}

/** Periods left out are unchanged; null removes that period's limit. */
export interface OrganizationSpendUpdate {
    limits: Partial<SpendLimits>;
}
