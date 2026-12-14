import { NODE_COLORS, NodeType } from '@shared/models';

import { BasePort } from '../../models/port.model';

/** The outcomes of a decision, each with its own output port and its own route field on the node row. */
export type HumanApprovalOutcome = 'approved' | 'rejected' | 'timeout';

export interface HumanApprovalRoute {
    outcome: HumanApprovalOutcome;
    /** The output port's role. */
    role: string;
    label: string;
    /** The bulk-save / `GraphDto` field holding the route's target node id (`*_temp_id` next to it on save). */
    nextNodeIdField: 'approved_next_node_id' | 'rejected_next_node_id' | 'timeout_next_node_id';
    nextNodeTempIdField: 'approved_next_node_temp_id' | 'rejected_next_node_temp_id' | 'timeout_next_node_temp_id';
}

/** In port order. The Timeout route exists only while the node's timeout is on. */
export const HUMAN_APPROVAL_ROUTES: readonly HumanApprovalRoute[] = [
    {
        outcome: 'approved',
        role: 'human-approval-approved',
        label: 'Approved',
        nextNodeIdField: 'approved_next_node_id',
        nextNodeTempIdField: 'approved_next_node_temp_id',
    },
    {
        outcome: 'rejected',
        role: 'human-approval-rejected',
        label: 'Rejected',
        nextNodeIdField: 'rejected_next_node_id',
        nextNodeTempIdField: 'rejected_next_node_temp_id',
    },
    {
        outcome: 'timeout',
        role: 'human-approval-timeout',
        label: 'Timeout',
        nextNodeIdField: 'timeout_next_node_id',
        nextNodeTempIdField: 'timeout_next_node_temp_id',
    },
];

/** The routes a node has: Approved and Rejected always, Timeout only while its timeout is on. */
export function humanApprovalRoutesFor(timeoutEnabled: boolean): readonly HumanApprovalRoute[] {
    return HUMAN_APPROVAL_ROUTES.filter((route) => route.outcome !== 'timeout' || timeoutEnabled);
}

const OUTCOME_TARGET_ROLES = [
    'python-in',
    'table-in',
    'end-in',
    'subgraph-in',
    'audio-to-text-in',
    'file-extractor-in',
    'task-in',
    'agent-in',
    'knowledge-retriever-in',
    'key-value-in',
    'human-approval-in',
];

const HUMAN_APPROVAL_INPUT_PORT: BasePort = {
    port_type: 'input',
    role: 'human-approval-in',
    multiple: true,
    label: 'In',
    allowedConnections: [
        'project-out',
        'python-out',
        'start-start',
        'table-out',
        'file-extractor-out',
        'subgraph-out',
        'audio-to-text-out',
        'webhook-trigger-out',
        'telegram-trigger-out',
        'schedule-trigger-out',
        'task-out',
        'agent-out',
        'knowledge-retriever-out',
        'key-value-out',
        ...HUMAN_APPROVAL_ROUTES.map((route) => route.role),
    ],
    position: 'left',
    color: NODE_COLORS[NodeType.HUMAN_APPROVAL],
};

function outcomePort(route: HumanApprovalRoute): BasePort {
    return {
        port_type: 'output',
        role: route.role,
        multiple: false,
        label: route.label,
        allowedConnections: OUTCOME_TARGET_ROLES,
        position: 'right',
        color: NODE_COLORS[NodeType.HUMAN_APPROVAL],
    };
}

/** Every port the node can have; the Timeout port is drawn only while the timeout is on. */
export const DEFAULT_HUMAN_APPROVAL_NODE_PORTS: BasePort[] = [
    HUMAN_APPROVAL_INPUT_PORT,
    ...HUMAN_APPROVAL_ROUTES.map(outcomePort),
];

/** The ports a node of this type is drawn with. */
export function humanApprovalPortsFor(timeoutEnabled: boolean): BasePort[] {
    return [HUMAN_APPROVAL_INPUT_PORT, ...humanApprovalRoutesFor(timeoutEnabled).map(outcomePort)];
}
