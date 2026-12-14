import { AuthorshipFields } from '@shared/models';

import { NodeIdentityDto } from './node-identity.model';
import { NumberedNodeDto } from './numbered-node-dto.model';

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
    timeout_enabled: boolean;
    timeout_seconds: number | null;
}

export interface GetHumanApprovalNodeRequest
    extends Omit<HumanApprovalNodeData, 'approvers'>, AuthorshipFields, NodeIdentityDto, NumberedNodeDto {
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
