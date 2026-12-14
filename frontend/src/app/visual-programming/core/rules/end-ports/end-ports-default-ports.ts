import { NODE_COLORS, NodeType } from '@shared/models';

import { BasePort } from '../../models/port.model';

export const DEFAULT_END_NODE_PORTS: BasePort[] = [
    {
        port_type: 'input',
        role: 'end-in',
        multiple: true,
        label: 'In',
        allowedConnections: [
            'project-out',
            'python-out',
            'file-extractor-out',
            'table-out',
            'subgraph-out',
            'audio-to-text-out',
            'webhook-trigger-out',
            'telegram-trigger-out',
            'schedule-trigger-out',
            'task-out',
            'decision-default',
            'decision-error',
            'agent-out',
            'knowledge-retriever-out',
            'key-value-out',
            'human-approval-approved',
            'human-approval-rejected',
            'human-approval-answered',
            'human-approval-timeout',
        ],
        position: 'left',
        color: NODE_COLORS[NodeType.END],
    },
];
