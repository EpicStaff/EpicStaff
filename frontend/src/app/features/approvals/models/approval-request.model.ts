/** Where a request stands. Every status except `pending` is shown on the Decided tab. */
export type ApprovalRequestStatus = 'pending' | 'approved' | 'rejected' | 'timed_out' | 'cancelled';

/** The list to read: the open requests, or every other one. */
export type ApprovalListStatus = 'pending' | 'decided';

/** What an approver can decide in the app. */
export type ApprovalDecision = 'approved' | 'rejected';

/** The code of a decision refused because the request is no longer open. */
export const ALREADY_DECIDED = 'already_decided';

export interface ApprovalRequestFlow {
    id: number;
    name: string;
}

/** An approval request in which the current user is a listed approver. */
export interface ApprovalRequest {
    id: number;
    status: ApprovalRequestStatus;
    message: string;
    flow: ApprovalRequestFlow;
    session_id: number;
    created_at: string;
    expires_at: string | null;
    decided_at: string | null;
    decided_by_display: string | null;
    decision_comment: string | null;
    /** The user may open the session (FLOWS:READ on the flow). */
    can_open_session: boolean;
}

export interface DecideApprovalRequest {
    decision: ApprovalDecision;
    comment?: string;
}
