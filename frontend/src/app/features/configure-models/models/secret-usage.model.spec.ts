import { NodeType, SecretUsageResponse } from '@shared/models';

import { SecretUsageFlowCategory, toSecretUsageSummary } from './secret-usage.model';

describe('toSecretUsageSummary flow nodes', () => {
    it('numbers same-named nodes, shows a node using the secret in pre and post code once, and an unnumbered node by name', () => {
        const response: SecretUsageResponse = {
            readable_total: 1,
            hidden_total: 0,
            categories: [
                {
                    key: 'flows',
                    items: [
                        {
                            id: 7,
                            name: 'Billing',
                            nodes: [
                                { id: 11, node_number: 1, name: 'Fetch', node_type: NodeType.PYTHON, code_field: null },
                                { id: 12, node_number: 2, name: 'Fetch', node_type: NodeType.PYTHON, code_field: null },
                                {
                                    id: 21,
                                    node_number: 3,
                                    name: 'Route',
                                    node_type: NodeType.CLASSIFICATION_TABLE,
                                    code_field: 'pre',
                                },
                                {
                                    id: 21,
                                    node_number: 3,
                                    name: 'Route',
                                    node_type: NodeType.CLASSIFICATION_TABLE,
                                    code_field: 'post',
                                },
                                {
                                    id: 31,
                                    node_number: null,
                                    name: 'Hook',
                                    node_type: NodeType.WEBHOOK_TRIGGER,
                                    code_field: null,
                                },
                            ],
                        },
                    ],
                },
            ],
        };

        const flows = toSecretUsageSummary(response).categories[0] as SecretUsageFlowCategory;

        expect(flows.items[0].nodes.map(({ id, name }) => ({ id, name }))).toEqual([
            { id: 11, name: 'Fetch #1' },
            { id: 12, name: 'Fetch #2' },
            { id: 21, name: 'Route #3' },
            { id: 31, name: 'Hook' },
        ]);
    });
});
