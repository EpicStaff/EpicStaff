import { DashboardTriggerType } from '../models/dashboard-report.model';
import { DASHBOARD_TRIGGER_TYPES } from './dashboard-trigger-types';

export const UNKNOWN_SESSION_TRIGGER = 'unknown';

export const DASHBOARD_SESSION_TRIGGERS: Record<string, { icon: string; label: string }> = {
    manual: { icon: 'ti-player-play', label: 'Manual run' },
    [DashboardTriggerType.Schedule]: DASHBOARD_TRIGGER_TYPES[DashboardTriggerType.Schedule],
    [DashboardTriggerType.Webhook]: DASHBOARD_TRIGGER_TYPES[DashboardTriggerType.Webhook],
    [DashboardTriggerType.Telegram]: DASHBOARD_TRIGGER_TYPES[DashboardTriggerType.Telegram],
    parent_flow: { icon: 'ti-hierarchy-2', label: 'Another flow' },
    [UNKNOWN_SESSION_TRIGGER]: { icon: 'ti-help-circle', label: 'Unknown' },
};

export function sessionTriggerType(type: string): { icon: string; label: string } {
    return DASHBOARD_SESSION_TRIGGERS[type] ?? DASHBOARD_SESSION_TRIGGERS[UNKNOWN_SESSION_TRIGGER];
}
