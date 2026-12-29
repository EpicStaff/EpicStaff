import { AuthorshipFields } from '@shared/models';

import { NodeIdentityDto } from './node-identity.model';
import { NumberedNodeDto } from './numbered-node-dto.model';

/** The form approvers answer in: Approve / Reject, one or several of the author's options, or free text. */
export type HumanApprovalResponseType = 'boolean' | 'choices' | 'text';

/** The names the panel's Form select shows, in its order. */
export const HUMAN_APPROVAL_FORM_LABELS: Readonly<Record<HumanApprovalResponseType, string>> = {
    boolean: 'Boolean',
    choices: 'Choices',
    text: 'Text',
};

/**
 * What the node's panel edits. The routes are not here: they live only in the canvas connections of the
 * node's outcome ports and are read from there on save (see `human-approval-routes.util.ts`).
 */
export interface HumanApprovalNodeData {
    message: string;
    /** What is saved: the listed members. */
    approver_user_ids: number[];
    /** Display only, never saved: the listed members' names, so a reader without the member list sees them. */
    approvers: ListedApprover[];
    /**
     * Read-only, never saved: whether a listed member is still active in the organization. Unknown (`undefined`) in a
     * version, and after the approvers changed until the next save.
     */
    has_active_approvers?: boolean;
    response_type: HumanApprovalResponseType;
    /** The Choices options in the author's order; `[]` for the other forms. */
    choices: string[];
    /** Choices only; `false` for the other forms. */
    allow_multiple_choices: boolean;
    /** Choices only: approvers may type their own answer instead of the listed options; `false` for the other forms. */
    allow_other_answer: boolean;
    timeout_enabled: boolean;
    timeout_seconds: number | null;
}

/** Optional in a DTO: a version saved before the forms existed has none. */
type HumanApprovalFormField = 'response_type' | 'choices' | 'allow_multiple_choices' | 'allow_other_answer';

export interface GetHumanApprovalNodeRequest
    extends
        Omit<HumanApprovalNodeData, 'approvers' | HumanApprovalFormField>,
        Partial<Pick<HumanApprovalNodeData, HumanApprovalFormField>>,
        AuthorshipFields,
        NodeIdentityDto,
        NumberedNodeDto {
    /** Read-only: the listed members that are still active, sorted by id. Writes send `approver_user_ids`. */
    approvers?: ListedApprover[];
    id: number;
    created_at: string;
    graph: number;
    node_name: string;
    input_map: Record<string, unknown>;
    output_variable_path: string | null;
    metadata: Record<string, unknown>;
    approved_next_node_id: number | null;
    rejected_next_node_id: number | null;
    answered_next_node_id?: number | null;
    timeout_next_node_id: number | null;
}

/** `GET graphs/<id>/approver-candidates/`: an active member of the flow's organization. */
export interface ApproverCandidate {
    id: number;
    /** The full name, or the email when the name is empty. */
    name: string;
    email: string;
}

/**
 * A listed member as the node shows it. `id` is `null` only for a version snapshot, which keeps members by email
 * because user ids differ between organizations.
 */
export interface ListedApprover extends Omit<ApproverCandidate, 'id'> {
    id: number | null;
}
