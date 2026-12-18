import { GraphSessionStatus } from '../../models';
import { StatusBadgeTone } from './status-badge.model';

/** How a flow run's status shows as a status badge. */
export interface GraphSessionStatusView {
    label: string;
    /** For a narrow column: the same status in fewer words. */
    shortLabel: string;
    tone: StatusBadgeTone;
    /** Null for a stopped run: its badge draws a stop square instead. */
    icon: string | null;
}

/** The one place a run status gets its label, colour and icon: the run headers, the sessions table, its filter. */
export const GRAPH_SESSION_STATUS_VIEWS: Readonly<Record<GraphSessionStatus, GraphSessionStatusView>> = {
    [GraphSessionStatus.RUNNING]: { label: 'Running', shortLabel: 'Running', tone: 'info', icon: 'player-play' },
    [GraphSessionStatus.ERROR]: { label: 'Error', shortLabel: 'Error', tone: 'error', icon: 'alert-triangle' },
    [GraphSessionStatus.ENDED]: { label: 'Completed', shortLabel: 'Completed', tone: 'accent', icon: 'check' },
    [GraphSessionStatus.WAITING_FOR_USER]: {
        label: 'Waiting for User',
        shortLabel: 'Waiting',
        tone: 'orange',
        icon: 'hourglass',
    },
    [GraphSessionStatus.PENDING]: { label: 'Pending', shortLabel: 'Pending', tone: 'warning', icon: 'loader' },
    [GraphSessionStatus.EXPIRED]: { label: 'Expired', shortLabel: 'Expired', tone: 'neutral', icon: 'expired' },
    [GraphSessionStatus.STOP]: { label: 'Stopped', shortLabel: 'Stopped', tone: 'error', icon: null },
};

/** A status the app does not know yet (a newer backend). */
export const UNKNOWN_GRAPH_SESSION_STATUS_VIEW: GraphSessionStatusView = {
    label: 'Unknown',
    shortLabel: 'Unknown',
    tone: 'neutral',
    icon: 'help-circle',
};
