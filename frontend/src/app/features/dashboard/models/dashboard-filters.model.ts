export enum DashboardPeriodUnit {
    Day = 'day',
    Month = 'month',
    Year = 'year',
}

export enum DashboardRunType {
    All = 'all',
    Live = 'live',
    Test = 'test',
}

export interface DashboardFilters {
    from: Date;
    to: Date;
    unit: DashboardPeriodUnit;
}

export const DEFAULT_DASHBOARD_DAYS = 14;
