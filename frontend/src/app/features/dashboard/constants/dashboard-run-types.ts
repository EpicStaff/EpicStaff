import { DashboardRunType } from '../models/dashboard-filters.model';

export const DASHBOARD_RUN_TYPES: { type: DashboardRunType; label: string }[] = [
    { type: DashboardRunType.All, label: 'All' },
    { type: DashboardRunType.Live, label: 'Live' },
    { type: DashboardRunType.Test, label: 'Test' },
];
