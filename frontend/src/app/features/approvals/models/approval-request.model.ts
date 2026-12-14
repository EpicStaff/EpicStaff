/** Where a request stands. Every status except `pending` is shown on the Decided tab. */
export type ApprovalRequestStatus = 'pending' | 'approved' | 'rejected' | 'answered' | 'timed_out' | 'cancelled';

/** The list to read: the open requests, or every other one. */
export type ApprovalListStatus = 'pending' | 'decided';

/** What an approver can decide on a Boolean request. */
export type ApprovalDecision = 'approved' | 'rejected';

/** How the request asks: Approve / Reject, one or several of the author's options, or free text. */
export type ApprovalResponseType = 'boolean' | 'choices' | 'text';

/** Boolean: `true` for approved. Choices: the option, or the options in the order of `choices`. Text: the text. */
export type ApprovalAnswer = boolean | string | string[];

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
    response_type: ApprovalResponseType;
    /** The options of a Choices request, in the author's order; empty for the other forms. */
    choices: string[];
    allow_multiple_choices: boolean;
    answer: ApprovalAnswer | null;
}

export interface DecideBooleanRequest {
    decision: ApprovalDecision;
    comment?: string;
}

export interface AnswerRequest {
    answer: string | string[];
}

export type DecideApprovalRequest = DecideBooleanRequest | AnswerRequest;
