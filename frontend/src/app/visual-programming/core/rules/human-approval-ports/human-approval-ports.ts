import { NODE_COLORS, NodeType } from '@shared/models';

import { HumanApprovalNodeData, HumanApprovalResponseType } from '../../models/human-approval-node.model';
import { BasePort } from '../../models/port.model';

/** The outcomes of a decision, each with its own output port and its own route field on the node row. */
export type HumanApprovalOutcome = 'approved' | 'rejected' | 'answered' | 'timeout';

export interface HumanApprovalRoute {
    outcome: HumanApprovalOutcome;
    /** The output port's role. */
    role: string;
    label: string;
    /** The bulk-save / `GraphDto` field holding the route's target node id (`*_temp_id` next to it on save). */
    nextNodeIdField: `${HumanApprovalOutcome}_next_node_id`;
    nextNodeTempIdField: `${HumanApprovalOutcome}_next_node_temp_id`;
}

/** What decides the outputs of a node; a missing form is Boolean. */
export type HumanApprovalRouteSettings = Partial<Pick<HumanApprovalNodeData, 'response_type' | 'timeout_enabled'>>;

const FORM_OUTCOMES: Record<HumanApprovalResponseType, readonly HumanApprovalOutcome[]> = {
    boolean: ['approved', 'rejected'],
    choices: ['answered'],
    text: ['answered'],
};

/** In port order. A node has the routes of its form, and Timeout only while its timeout is on. */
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
        outcome: 'answered',
        role: 'human-approval-answered',
        label: 'Answered',
        nextNodeIdField: 'answered_next_node_id',
        nextNodeTempIdField: 'answered_next_node_temp_id',
    },
    {
        outcome: 'timeout',
        role: 'human-approval-timeout',
        label: 'Timeout',
        nextNodeIdField: 'timeout_next_node_id',
        nextNodeTempIdField: 'timeout_next_node_temp_id',
    },
];

/** The routes a node has: Approved and Rejected for Boolean, Answered for Choices and Text, plus Timeout while on. */
export function humanApprovalRoutesFor(settings: HumanApprovalRouteSettings): readonly HumanApprovalRoute[] {
    const formOutcomes = FORM_OUTCOMES[settings.response_type ?? 'boolean'] ?? FORM_OUTCOMES.boolean;
    return HUMAN_APPROVAL_ROUTES.filter(
        (route) =>
            formOutcomes.includes(route.outcome) || (route.outcome === 'timeout' && settings.timeout_enabled === true)
    );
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

/** Every port the node can have; a node draws only those of its form (`humanApprovalPortsFor`). */
export const DEFAULT_HUMAN_APPROVAL_NODE_PORTS: BasePort[] = [
    HUMAN_APPROVAL_INPUT_PORT,
    ...HUMAN_APPROVAL_ROUTES.map(outcomePort),
];

/** The ports a node of this type is drawn with. */
export function humanApprovalPortsFor(settings: HumanApprovalRouteSettings): BasePort[] {
    return [HUMAN_APPROVAL_INPUT_PORT, ...humanApprovalRoutesFor(settings).map(outcomePort)];
}
