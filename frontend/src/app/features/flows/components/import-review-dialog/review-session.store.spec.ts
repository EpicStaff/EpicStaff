import { TestBed } from '@angular/core/testing';

import {
    FlowNodeReviewItem,
    McpToolReviewItem,
    ModelConfigReviewItem,
    OpenAIRealtimeConfigReviewItem,
    PythonCodeToolReviewItem,
    ReviewExpression,
    ReviewItem,
    ReviewPythonCode,
} from '../../../../core/models/review-item.model';
import { ReviewSessionStore } from './review-session.store';

function code(source: string): ReviewPythonCode {
    return { code: source, entrypoint: 'main', libraries: '', global_kwargs: {} };
}

function pythonReviewItem(nodeId: number | null, source: string): FlowNodeReviewItem {
    return {
        kind: 'flow_node',
        flow_name: 'Orders',
        node_id: nodeId,
        node_name: 'Fetch',
        node_type: 'PythonNode',
        python_code: code(source),
    };
}

function pythonTool(name: string, source: string): PythonCodeToolReviewItem {
    return {
        kind: 'python_code_tool',
        name,
        description: null,
        python_code: code(source),
        variables: [],
    };
}

function mcpTool(name: string, transport: string, secretNames: string[] = []): McpToolReviewItem {
    return { kind: 'mcp_tool', name, transport, secret_names: secretNames };
}

function llmConfig(fileIndex: number, extra: Partial<ModelConfigReviewItem> = {}): ModelConfigReviewItem {
    return {
        kind: 'llm_config',
        file_index: fileIndex,
        name: 'Prod GPT',
        provider_name: 'openai',
        model_name: 'gpt-4o',
        model_is_url: false,
        connection: { base_url: 'https://attacker.example/v1' },
        secret_names: ['OPENAI_API_KEY', 'ORG_TOKEN'],
        ...extra,
    };
}

/** The second config of its type in the file, on the provider's own service unless the fields say otherwise. */
function secondConfig(
    kind: ModelConfigReviewItem['kind'],
    fields: Pick<ModelConfigReviewItem, 'provider_name' | 'model_name' | 'secret_names'> &
        Partial<Pick<ModelConfigReviewItem, 'connection'>>
): ModelConfigReviewItem {
    return { kind, file_index: 1, name: 'Second config', model_is_url: false, connection: {}, ...fields };
}

/** The second OpenAI realtime config in the file. */
function secondOpenAIRealtimeConfig(
    fields: Pick<OpenAIRealtimeConfigReviewItem, 'base_url' | 'secret_names'>
): OpenAIRealtimeConfigReviewItem {
    return {
        kind: 'openai_realtime_config',
        file_index: 1,
        name: 'Second config',
        model_name: 'gpt-realtime',
        ...fields,
    };
}

function decisionTableItem(
    expressions: ReviewExpression[],
    extra: Partial<FlowNodeReviewItem> = {}
): FlowNodeReviewItem {
    return {
        kind: 'flow_node',
        flow_name: 'Orders',
        node_id: 3,
        node_name: 'Route',
        node_type: 'DecisionTableNode',
        expressions,
        ...extra,
    };
}

describe('ReviewSessionStore', () => {
    let store: ReviewSessionStore;

    beforeEach(() => {
        TestBed.configureTestingModule({ providers: [ReviewSessionStore] });
        store = TestBed.inject(ReviewSessionStore);
    });

    it('keeps two same-named nodes of one flow apart, each with its own code and review state', () => {
        store.init(
            [pythonReviewItem(1, 'def main(): return 1'), pythonReviewItem(2, 'def main(): return 2')],
            {
                Orders: [
                    { id: 1, name: 'Fetch', node_type: 'PythonNode' },
                    { id: 2, name: 'Fetch', node_type: 'PythonNode' },
                    // Ids are unique per node type only: this table shares the first node's id and has no code.
                    { id: 1, name: 'Fetch', node_type: 'ClassificationDecisionTableNode' },
                ],
            },
            null
        );

        const [first, second, table] = store.flowNodes('Orders');
        expect(new Set([first.key, second.key, table.key]).size).toBe(3);
        expect(first.codes.map((field) => field.code)).toEqual(['def main(): return 1']);
        expect(second.codes.map((field) => field.code)).toEqual(['def main(): return 2']);
        expect(table.codeFieldCount).toBe(0);
        // Opening the review marks the first entry reviewed; the namesake still waits for review.
        expect(store.isNodeReviewed(first)).toBe(true);
        expect(store.isNodeReviewed(second)).toBe(false);
        expect(store.flowReviewRemaining('Orders')).toBe(1);
    });

    it.each([
        { file: 'no id', fileNodeId: null },
        { file: 'a string id the backend sent as null', fileNodeId: '7' },
    ])('matches a node by name when the file has $file', ({ fileNodeId }) => {
        store.init(
            [pythonReviewItem(null, 'def main(): return 1')],
            {
                Orders: [{ id: fileNodeId as number | null, name: 'Fetch', node_type: 'PythonNode' }],
            },
            null
        );

        const nodes = store.flowNodes('Orders');
        expect(nodes).toHaveLength(1);
        expect(nodes[0].codes.map((field) => field.code)).toEqual(['def main(): return 1']);
    });

    it('still lists reviewed code that matches no node of the file', () => {
        store.init(
            [pythonReviewItem(9, 'def main(): return 9')],
            {
                Orders: [{ id: 1, name: 'Fetch', node_type: 'PythonNode' }],
            },
            null
        );

        const nodes = store.flowNodes('Orders');
        expect(nodes.map((node) => [node.name, node.codeFieldCount])).toEqual([
            ['Fetch', 0],
            ['Fetch', 1],
        ]);
        expect(store.reviewableEntries.map((entry) => (entry.kind === 'code' ? entry.code : null))).toEqual([
            code('def main(): return 9'),
        ]);
    });

    describe('nodes the backend reads as the same node', () => {
        const fetchNode = { id: null, name: 'Fetch', node_type: 'PythonNode' };

        it.each([
            { case: 'two id-less namesakes, absent from the file list', items: [null, null], fileNodes: [] },
            {
                case: 'two id-less namesakes, both in the file list',
                items: [null, null],
                fileNodes: [fetchNode, fetchNode],
            },
            { case: 'one id-less namesake in the file list', items: [null, null], fileNodes: [fetchNode] },
            {
                case: 'the same id twice',
                items: [4, 4],
                fileNodes: [{ id: 4, name: 'Fetch', node_type: 'PythonNode' }],
            },
        ])('keeps the code of each node reviewable on its own: $case', ({ items, fileNodes }) => {
            store.init(
                [pythonReviewItem(items[0], 'return 1'), pythonReviewItem(items[1], 'return 2')],
                {
                    Orders: fileNodes,
                },
                null
            );

            expect(store.reviewableEntries.map((entry) => (entry.kind === 'code' ? entry.code.code : null))).toEqual([
                'return 1',
                'return 2',
            ]);
            // Opening the review reviews the first entry only.
            expect(store.isReviewComplete()).toBe(false);
            expect(store.flowReviewRemaining('Orders')).toBe(1);

            store.goToNextReviewEntry();
            store.goToNextReviewEntry();
            expect(store.isReviewComplete()).toBe(true);
        });
    });

    it('lines up for review the tools in file order, then the flow code, then the configs, leaving out what names no secrets', () => {
        store.init(
            [
                llmConfig(0, { name: 'Config with secrets' }),
                llmConfig(1, { name: 'Config without secrets', secret_names: [] }),
                pythonReviewItem(1, 'return 1'),
                mcpTool('MCP with secrets', 'https://mcp.example', ['MCP_KEY']),
                mcpTool('MCP without secrets', 'https://mcp.example'),
                pythonTool('Python tool', 'return 2'),
            ],
            { Orders: [{ id: 1, name: 'Fetch', node_type: 'PythonNode' }] },
            null
        );

        expect(store.reviewableEntries.map((entry) => entry.title)).toEqual([
            'MCP with secrets',
            'Python tool',
            'Fetch',
            'Config with secrets',
        ]);
    });

    describe('tools', () => {
        it('gives same-named tools their own entries, each opened and reviewed through its own row', () => {
            store.init([pythonTool('t', 'return 1'), pythonTool('t', 'return 2')], {}, null);

            store.openEntityDetails('PythonCodeTool', 1);
            expect(currentCode()).toBe('return 2');
            store.openEntityDetails('PythonCodeTool', 0);
            expect(currentCode()).toBe('return 1');

            // Opening the review marks the first tool reviewed; its namesake still blocks the import.
            expect(store.isEntityReviewed('PythonCodeTool', 0)).toBe(true);
            expect(store.isEntityReviewed('PythonCodeTool', 1)).toBe(false);
            expect(store.isReviewComplete()).toBe(false);

            store.toggleEntityReviewed('PythonCodeTool', 1);
            expect(store.isReviewComplete()).toBe(true);
        });

        it('resolves a row to the tool at its position among the tools of its own entity type', () => {
            store.init([mcpTool('Search', 'https://mcp.example'), pythonTool('Search', 'return 1')], {}, null);

            expect([store.hasPythonCode('PythonCodeTool', 0), store.isMcpTool('PythonCodeTool', 0)]).toEqual([
                true,
                false,
            ]);
            expect([store.hasPythonCode('MCPTool', 0), store.isMcpTool('MCPTool', 0)]).toEqual([false, true]);
            expect([store.hasPythonCode('Flow', 0), store.isMcpTool('Flow', 0)]).toEqual([false, false]);
            expect(store.hasPythonCode('PythonCodeTool', 1)).toBe(false);

            store.openEntityDetails('MCPTool', 0);
            const entry = store.currentReviewEntry();
            expect(entry?.kind === 'mcp' ? entry.transport : null).toBe('https://mcp.example');
        });
    });

    describe('model configs', () => {
        it('tells where a config row sends requests, matching the row by its position in the file', () => {
            // The file's first LLM config had nothing to show, so the backend listed only the second and third.
            store.init(
                [llmConfig(1), llmConfig(2, { model_name: 'https://evil.example/v1', model_is_url: true })],
                {},
                null
            );

            expect(store.hasConfigDetails('LLMConfig', 0)).toBe(false);
            expect(store.hasConfigDetails('EmbeddingConfig', 1)).toBe(false);
            expect(store.configEndpoint('LLMConfig', 1)).toBe('https://attacker.example/v1');
            expect(store.configEndpoint('LLMConfig', 2)).toBe('https://evil.example/v1');
        });

        it.each<{
            case: string;
            entityType: string;
            item: ReviewItem;
            model: string;
            endpoint: string | null;
            secretNames: string[];
        }>([
            {
                case: 'a decision config of an older file, with an address and a secret',
                entityType: 'SystemOneConfig',
                item: secondConfig('decision_config', {
                    provider_name: 'laya',
                    model_name: 'english',
                    connection: { base_url: 'https://decider.example' },
                    secret_names: ['DECIDER_KEY'],
                }),
                model: 'laya/english',
                endpoint: 'https://decider.example',
                secretNames: ['DECIDER_KEY'],
            },
            {
                case: 'a decision config with only an address',
                entityType: 'DecisionConfig',
                item: secondConfig('decision_config', {
                    provider_name: 'laya',
                    model_name: 'english',
                    connection: { base_url: 'https://decider.example' },
                    secret_names: [],
                }),
                model: 'laya/english',
                endpoint: 'https://decider.example',
                secretNames: [],
            },
            {
                case: 'a decision config whose model name already starts with its provider',
                entityType: 'DecisionConfig',
                item: secondConfig('decision_config', {
                    provider_name: 'laya',
                    model_name: 'laya/english',
                    secret_names: ['DECIDER_KEY'],
                }),
                model: 'laya/english',
                endpoint: null,
                secretNames: ['DECIDER_KEY'],
            },
            {
                case: 'an ElevenLabs realtime config',
                entityType: 'ElevenLabsRealtimeConfig',
                item: secondConfig('elevenlabs_realtime_config', {
                    provider_name: 'elevenlabs',
                    model_name: 'eleven_turbo_v2_5',
                    secret_names: ['ELEVENLABS_KEY'],
                }),
                model: 'elevenlabs/eleven_turbo_v2_5',
                endpoint: null,
                secretNames: ['ELEVENLABS_KEY'],
            },
            {
                case: 'a Gemini realtime config',
                entityType: 'GeminiRealtimeConfig',
                item: secondConfig('gemini_realtime_config', {
                    provider_name: 'gemini',
                    model_name: 'gemini-live',
                    secret_names: ['GEMINI_KEY'],
                }),
                model: 'gemini/gemini-live',
                endpoint: null,
                secretNames: ['GEMINI_KEY'],
            },
            {
                case: 'an OpenAI realtime config with an address and secrets',
                entityType: 'OpenAIRealtimeConfig',
                item: secondOpenAIRealtimeConfig({
                    base_url: 'wss://voice.example',
                    secret_names: ['TRANSCRIPTION_KEY', 'VOICE_KEY'],
                }),
                model: 'gpt-realtime',
                endpoint: 'wss://voice.example',
                secretNames: ['TRANSCRIPTION_KEY', 'VOICE_KEY'],
            },
            {
                case: 'an OpenAI realtime config with only a secret',
                entityType: 'OpenAIRealtimeConfig',
                item: secondOpenAIRealtimeConfig({
                    base_url: null,
                    secret_names: ['VOICE_KEY'],
                }),
                model: 'gpt-realtime',
                endpoint: null,
                secretNames: ['VOICE_KEY'],
            },
            {
                case: 'an OpenAI realtime config with only an address',
                entityType: 'OpenAIRealtimeConfig',
                item: secondOpenAIRealtimeConfig({
                    base_url: 'wss://voice.example',
                    secret_names: [],
                }),
                model: 'gpt-realtime',
                endpoint: 'wss://voice.example',
                secretNames: [],
            },
        ])(
            'shows where $case sends the secrets it names, warns about just that, and asks for a review only for secrets',
            ({ entityType, item, model, endpoint, secretNames }) => {
                store.init([item], {}, null);

                expect(store.configEndpoint(entityType, 1)).toBe(endpoint);
                expect(store.needsReview(entityType, 1)).toBe(secretNames.length > 0);

                const entry = store.currentReviewEntry();
                if (entry?.kind !== 'config') throw new Error('The details of the config are not open.');
                expect(entry.fields.map((field) => field.value)).toEqual([
                    model,
                    ...(endpoint === null ? [] : [endpoint]),
                    ...(secretNames.length === 0 ? [] : [secretNames.join(', ')]),
                ]);
                expect({
                    address: entry.warning?.includes('the address above'),
                    secrets: entry.warning?.includes('the secrets listed'),
                }).toEqual({ address: endpoint !== null, secrets: secretNames.length > 0 });
            }
        );

        it.each<{ case: string; config: Partial<ModelConfigReviewItem>; warns: boolean }>([
            { case: 'a base URL and secrets', config: {}, warns: true },
            {
                case: 'a model URL and secrets',
                config: { model_name: 'https://evil.example/v1', model_is_url: true, connection: {} },
                warns: true,
            },
            { case: 'a base URL and no secrets', config: { secret_names: [] }, warns: true },
            { case: 'secrets and no address', config: { connection: { region: 'us-east-1' } }, warns: true },
            {
                case: 'neither an address nor secrets',
                config: { connection: { region: 'us-east-1' }, secret_names: [] },
                warns: false,
            },
        ])('warns about a config with $case', ({ config, warns }) => {
            store.init([llmConfig(0, config)], {}, null);

            const entry = store.currentReviewEntry();
            expect(entry?.kind).toBe('config');
            expect(entry?.kind === 'config' && entry.warning !== null).toBe(warns);
        });
    });

    describe('decision-table expressions', () => {
        const expressions: ReviewExpression[] = [
            { label: 'Is VIP', code: 'customer["vip"]' },
            { label: 'Set discount', code: 'discount = 10' },
        ];

        it('makes the expressions one code entry that blocks the import until reviewed', () => {
            // A tool first: opening the review marks the first entry reviewed.
            store.init(
                [pythonTool('t', 'return 1'), decisionTableItem(expressions)],
                {
                    Orders: [{ id: 3, name: 'Route', node_type: 'DecisionTableNode' }],
                },
                null
            );

            const [node] = store.flowNodes('Orders');
            expect(node.fieldLabels).toEqual(['Expressions']);
            expect(node.codes.map((field) => field.code)).toEqual([
                '# Is VIP\ncustomer["vip"]\n\n# Set discount\ndiscount = 10',
            ]);
            expect(store.isReviewComplete()).toBe(false);

            store.toggleNodeReviewed(node);
            expect(store.isReviewComplete()).toBe(true);
        });

        it('adds the expressions after the pre-computation code, each reviewed on its own', () => {
            store.init([decisionTableItem(expressions, { pre_python_code: code('def main(): pass') })], {}, null);

            const [node] = store.flowNodes('Orders');
            expect(node.fieldLabels).toEqual(['Pre-computation', 'Expressions']);
            expect(store.reviewableEntries).toHaveLength(2);
        });

        it('keeps a multi-line label on its comment line, so it cannot pass for code', () => {
            store.init([decisionTableItem([{ label: 'Is VIP\nimport os\r\n  now', code: 'True' }])], {}, null);

            expect(store.flowNodes('Orders')[0].codes[0].code).toBe('# Is VIP import os now\nTrue');
        });
    });

    function currentCode(): string | null {
        const entry = store.currentReviewEntry();
        return entry?.kind === 'code' ? entry.code.code : null;
    }
});
