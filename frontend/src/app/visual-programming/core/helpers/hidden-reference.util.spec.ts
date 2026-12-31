import { NodeType } from '@shared/models';

import { NodeModel } from '../models/node.model';
import { withCurrentReferenceNames } from './hidden-reference.util';

function node(
    type: NodeType,
    data: Record<string, unknown>,
    referenceNames?: Record<string, string | null>
): NodeModel {
    return { type, data, ...(referenceNames ? { referenceNames } : {}) } as unknown as NodeModel;
}

describe('withCurrentReferenceNames', () => {
    it.each([
        {
            case: 'an agent kept',
            previous: node(NodeType.AGENT, { agent_definition: 9 }, { agent_definition: 'Payroll' }),
            updated: node(NodeType.AGENT, { agent_definition: 9 }, { agent_definition: 'Payroll' }),
            names: { agent_definition: 'Payroll' },
        },
        {
            case: 'an agent re-pointed',
            previous: node(NodeType.AGENT, { agent_definition: 9 }, { agent_definition: 'Payroll' }),
            updated: node(NodeType.AGENT, { agent_definition: 10 }, { agent_definition: 'Payroll' }),
            names: {},
        },
        {
            case: 'a subflow re-pointed (its flow is data.id)',
            previous: node(NodeType.SUBGRAPH, { id: 9 }, { subgraph: 'Payroll flow' }),
            updated: node(NodeType.SUBGRAPH, { id: 40 }, { subgraph: 'Payroll flow' }),
            names: {},
        },
        {
            case: 'a subflow kept',
            previous: node(NodeType.SUBGRAPH, { id: 9 }, { subgraph: 'Payroll flow' }),
            updated: node(NodeType.SUBGRAPH, { id: 9, name: 'renamed node' }, { subgraph: 'Payroll flow' }),
            names: { subgraph: 'Payroll flow' },
        },
        {
            case: 'a hidden Telegram key kept (null on both sides)',
            previous: node(
                NodeType.TELEGRAM_TRIGGER,
                { telegram_bot_api_key_secret_id: null },
                { telegram_bot_api_key_secret_id: 'BOT' }
            ),
            updated: node(
                NodeType.TELEGRAM_TRIGGER,
                { telegram_bot_api_key_secret_id: null },
                { telegram_bot_api_key_secret_id: 'BOT' }
            ),
            names: { telegram_bot_api_key_secret_id: 'BOT' },
        },
        {
            case: 'a hidden Telegram key replaced by a picked one',
            previous: node(
                NodeType.TELEGRAM_TRIGGER,
                { telegram_bot_api_key_secret_id: null },
                { telegram_bot_api_key_secret_id: 'BOT' }
            ),
            updated: node(
                NodeType.TELEGRAM_TRIGGER,
                { telegram_bot_api_key_secret_id: 3 },
                { telegram_bot_api_key_secret_id: 'BOT' }
            ),
            names: {},
        },
        {
            case: 'a node without names',
            previous: node(NodeType.AGENT, { agent_definition: 9 }),
            updated: node(NodeType.AGENT, { agent_definition: 10 }),
            names: undefined,
        },
    ])('$case → $names', ({ previous, updated, names }) => {
        expect(withCurrentReferenceNames(previous, updated).referenceNames).toEqual(names);
    });
});
