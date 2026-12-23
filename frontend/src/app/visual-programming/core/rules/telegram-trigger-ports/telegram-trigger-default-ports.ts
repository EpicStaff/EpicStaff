import { NODE_COLORS, NodeType } from '@shared/models';

import { BasePort } from '../../models/port.model';

export const DEFAULT_TELEGRAM_TRIGGER_NODE_PORTS: BasePort[] = [
    {
        port_type: 'output',
        role: 'telegram-trigger-out',
        multiple: false,
        label: 'Out',
        allowedConnections: [
            'project-in',
            'python-in',
            'table-in',
            'file-extractor-in',
            'subgraph-in',
            'audio-to-text-in',
            'end-in',
            'task-in',
            'agent-in',
            'knowledge-retriever-in',
            'key-value-in',
            'human-approval-in',
        ],
        position: 'right',
        color: NODE_COLORS[NodeType.TELEGRAM_TRIGGER],
    },
];
