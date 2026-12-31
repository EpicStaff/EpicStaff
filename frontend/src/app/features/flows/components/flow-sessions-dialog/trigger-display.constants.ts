import { StatusBadgeTone } from '@shared/components';

import { SessionRunType, SessionTrigger, TriggerType } from '../../services/flows-sessions.service';

/** How a session's trigger shows as a status chip: its name, colour and sprite icon. */
export interface TriggerDisplay {
    label: string;
    tone: StatusBadgeTone;
    icon: string | null;
}

export const TRIGGER_DISPLAY: Record<TriggerType, TriggerDisplay> = {
    manual: { label: 'Manual Run', tone: 'neutral', icon: 'player-play' },
    webhook: { label: 'Webhook', tone: 'success', icon: 'world' },
    telegram: { label: 'Telegram', tone: 'info', icon: 'telegram' },
    schedule: { label: 'Schedule', tone: 'orange', icon: 'calendar' },
    parent_flow: { label: 'Another flow', tone: 'accent', icon: 'hierarchy-2' },
    dispatched_by_flow: { label: 'Dispatched by a flow', tone: 'accent', icon: 'send' },
};

export const UNKNOWN_TRIGGER_DISPLAY: TriggerDisplay = { label: 'Other', tone: 'neutral', icon: null };

export function getTriggerDisplay(triggerType: string): TriggerDisplay {
    const known = (TRIGGER_DISPLAY as Record<string, TriggerDisplay>)[triggerType];
    return known ?? { ...UNKNOWN_TRIGGER_DISPLAY, label: triggerType };
}

/** A session of some flow, named by both ids because a session page lives under its flow. */
export interface SessionRef {
    graphId: number;
    sessionId: number;
}

export interface StartedByFlowLink extends SessionRef {
    text: string;
    route: (string | number)[];
}

/**
 * The "Started by flow" link of a session dispatched by another flow. Null for other triggers and when the
 * starting session's flow is not visible, so the caller falls back to the plain label.
 */
export function getStartedByFlowLink(trigger: SessionTrigger | null | undefined): StartedByFlowLink | null {
    if (trigger?.trigger_type !== 'dispatched_by_flow') return null;
    const graphId = trigger.triggered_by_session_graph_id;
    const sessionId = trigger.trigger_id;
    if (graphId == null || sessionId == null) return null;
    return {
        graphId,
        sessionId,
        text: `Started by flow ${trigger.triggered_by_session_graph_name ?? graphId} (session #${sessionId})`,
        route: ['/graph', graphId, 'session', sessionId],
    };
}

/**
 * The text of a session dispatched by a flow the user cannot see: the backend sends its name without an id, so it
 * is shown with a lock and never linked. Null when the flow is visible (see `getStartedByFlowLink`) or unnamed.
 */
export function getHiddenStartedByFlowText(trigger: SessionTrigger | null | undefined): string | null {
    if (trigger?.trigger_type !== 'dispatched_by_flow' || trigger.triggered_by_session_graph_id != null) return null;
    const name = trigger.triggered_by_session_graph_name;
    return name ? `Started by flow ${name}` : null;
}

export function isTestRunTrigger(trigger: SessionTrigger | null | undefined): boolean {
    return trigger?.is_test_run === true;
}

export const SESSION_RUN_TYPE_LABELS: Record<SessionRunType, string> = { live: 'Live', test: 'Test' };

/** Sessions without a trigger (older runs) count as live. */
export function getSessionRunType(trigger: SessionTrigger | null | undefined): SessionRunType {
    return isTestRunTrigger(trigger) ? 'test' : 'live';
}
