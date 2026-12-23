import { ApiGetRequest } from '../../../core/models/api-request.model';

/** Where a request stands. Every status except `pending` is shown on the Closed tab. */
export type ApprovalRequestStatus = 'pending' | 'approved' | 'rejected' | 'answered' | 'timed_out' | 'cancelled';

/** The list to read: the open requests, or every other one. */
export type ApprovalListStatus = 'pending' | 'decided';

/** A status of the Closed tab: every status except `pending`. */
export type ApprovalClosedStatus = Exclude<ApprovalRequestStatus, 'pending'>;

/** The order of a list, by when the request came (Waiting) or was decided (Closed). */
export type ApprovalListOrder = 'oldest' | 'newest';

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
    /** The Human approval node's current name, or its name at the pause once the node is gone. */
    node_name: string;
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
    /** A Choices request also takes the approver's own answer, never together with listed options. */
    allow_other_answer: boolean;
    answer: ApprovalAnswer | null;
    /** Decided requests that offered "Other": true when the answer is the approver's own text; null otherwise. */
    other_option_selected: boolean | null;
}

/** What to read: a tab, narrowed by the toolbar, one page of it. */
export interface ApprovalListQuery {
    status: ApprovalListStatus;
    /** Matches the flow name, the node name and the question; empty for all. */
    search: string;
    responseType: ApprovalResponseType | null;
    /** Closed tab only; ignored on Waiting. */
    closedStatus: ApprovalClosedStatus | null;
    order: ApprovalListOrder;
    limit: number;
    offset: number;
}

/** One page of a tab, with the totals the tabs and the flow groups show. */
export interface ApprovalListPage extends ApiGetRequest<ApprovalRequest> {
    /** Each tab's total under the search and the type filter; the status filter is left out. */
    tab_counts: Record<ApprovalListStatus, number>;
    /** Per flow id on this page: the flow's total under every filter of the tab, not only the rows on the page. */
    flow_counts: Record<string, number>;
}

export interface DecideBooleanRequest {
    decision: ApprovalDecision;
    comment?: string;
}

export interface AnswerRequest {
    answer: string | string[];
}

/** The approver's own answer to a Choices request that allows "Other". */
export interface OtherAnswerRequest {
    other_answer: string;
}

export type DecideApprovalRequest = DecideBooleanRequest | AnswerRequest | OtherAnswerRequest;

/** The longest "Other" answer; the same limit as one listed option. */
export const OTHER_ANSWER_MAX_LENGTH = 200;

/** An `approval` event of the org's approvals stream: a request the user is an approver of opened or closed. */
export interface ApprovalStreamEvent {
    request_id: number;
    event: 'opened' | 'closed';
    status: ApprovalRequestStatus;
    decided_by_display: string | null;
}

/** What the approvals page hears from the stream: one event, or a reconnect after which it may have missed some. */
export type ApprovalLiveUpdate = { kind: 'approval'; event: ApprovalStreamEvent } | { kind: 'resync' };
