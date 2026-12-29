import { NODE_COLORS, NodeType } from '@shared/models';

import { BasePort } from '../../models/port.model';

export const DEFAULT_FILE_EXTRACTOR_NODE_PORTS: BasePort[] = [
    {
        port_type: 'input',
        role: 'file-extractor-in',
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
            'human-approval-approved',
            'human-approval-rejected',
            'human-approval-answered',
            'human-approval-timeout',
        ],
        position: 'left',
        color: NODE_COLORS[NodeType.FILE_EXTRACTOR],
    },

    {
        port_type: 'output',
        role: 'file-extractor-out',
        multiple: false,
        label: 'Out',
        allowedConnections: [
            'project-in',
            'python-in',
            'table-in',
            'file-extractor-in',
            'end-in',
            'subgraph-in',
            'audio-to-text-in',
            'task-in',
            'agent-in',
            'knowledge-retriever-in',
            'key-value-in',
            'human-approval-in',
        ],
        position: 'right',
        color: NODE_COLORS[NodeType.FILE_EXTRACTOR],
    },
];
