import { DecisionQuestion } from '@shared/models';

import { TEST_EXECUTION_TIMEOUT_LIMITS } from '../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { CdtExplanation, PromptConfig } from '../../core/models/classification-decision-table.model';
import { GetClassificationDecisionTableNodeRequest } from '../../core/models/classification-decision-table-node.model';
import { ConnectionModel } from '../../core/models/connection.model';
import { ConditionGroup } from '../../core/models/decision-table.model';
import { FlowModel } from '../../core/models/flow.model';
import { ClassificationDecisionTableNodeModel, NodeModel } from '../../core/models/node.model';
import { diffProjections } from '../diff/diff-fields';
import { projectNode } from '../diff/semantic-projections';
import { mapClassificationDecisionTableNodeToModel } from '../load/nodes/classification-decision-table-node.mapper';
import { getNodeDiff } from './diff';
import { buildBulkSavePayload } from './payload';

const FIRST: CdtExplanation = { text: 'Sends spam to the bin', fingerprint: 'f1', generatedBy: 'gpt-4o-mini' };
const SECOND: CdtExplanation = { text: 'Routes refunds', fingerprint: 'f2', generatedBy: 'gpt-4o-mini' };

const DTO: GetClassificationDecisionTableNodeRequest = {
    uuid: '00000000-0000-4000-8000-000000000044',
    created_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
    id: 21,
    graph: 1,
    node_number: 1,
    node_name: 'Triage',
    pre_python_code: null,
    pre_input_map: {},
    pre_output_variable_path: null,
    post_python_code: null,
    post_input_map: {},
    post_output_variable_path: null,
    prompt_configs: [],
    default_llm_config: null,
    default_next_node_id: null,
    next_error_node_id: null,
    condition_groups: [
        {
            id: 1,
            classification_decision_table_node: 21,
            group_name: 'Spam',
            order: 1,
            expression: 'score > 0.9',
            prompt: null,
            manipulation: null,
            continue_flag: false,
            route_code: 'spam',
            dock_visible: true,
            field_expressions: {},
            field_manipulations: {},
        },
    ],
    // Written in the reverse of sorted order, as a store that appended them would.
    metadata: { position: { x: 10, y: 20 }, explanations: { 'rule:route:spam': SECOND, 'node:pre': FIRST } },
};

function load(): ClassificationDecisionTableNodeModel {
    return mapClassificationDecisionTableNodeToModel(DTO);
}

function flow(nodes: NodeModel[], connections: ConnectionModel[] = []): FlowModel {
    return { nodes, connections, storageFilePermissions: [] };
}

function payloadFor(previous: FlowModel, current: FlowModel): Record<string, unknown>[] {
    const payload = buildBulkSavePayload(
        1,
        getNodeDiff(previous, current),
        { toCreate: [], toDelete: [], toUpdate: [] },
        current,
        new Map(),
        1,
        previous
    );
    return payload['classification_decision_table_node_list'] as Record<string, unknown>[];
}

describe('classification decision table save', () => {
    it('is not dirty when explanations only come back reordered, and sends a change as sorted metadata', () => {
        const reordered = { ...load(), explanations: { 'node:pre': FIRST, 'rule:route:spam': SECOND } };
        expect(getNodeDiff(flow([load()]), flow([reordered])).classificationDecisionTableNodes.toUpdate).toEqual([]);

        const before = load();
        const after: ClassificationDecisionTableNodeModel = {
            ...before,
            explanations: {
                'rule:route:spam': SECOND,
                'node:pre': { ...FIRST, fingerprint: 'f1-new' },
                'node:post': FIRST,
            },
        };

        const [item] = payloadFor(flow([before]), flow([after]));
        const metadata = item['metadata'] as Record<string, unknown>;

        expect(item['id']).toBe(21);
        expect(metadata['position']).toEqual({ x: 10, y: 20 });
        expect(Object.keys(metadata['explanations'] as object)).toEqual(['node:post', 'node:pre', 'rule:route:spam']);
        expect((metadata['explanations'] as Record<string, CdtExplanation>)['node:pre'].fingerprint).toBe('f1-new');
    });

    it('sends back the fallback LLM it loaded (none from an older server) and a change to it', () => {
        const fromOlderServer = mapClassificationDecisionTableNodeToModel(DTO);
        const [unset] = payloadFor(flow([]), flow([{ ...fromOlderServer, backendId: null }]));
        expect(unset['fallback_llm_config']).toBeNull();

        const saved = mapClassificationDecisionTableNodeToModel({ ...DTO, fallback_llm_config: 7 });
        const [loaded] = payloadFor(flow([]), flow([{ ...saved, backendId: null }]));
        expect(loaded['fallback_llm_config']).toBe(7);

        const changed = {
            ...saved,
            data: { ...saved.data, table: { ...saved.data.table, fallback_llm_config: null } },
        };
        const [item] = payloadFor(flow([saved]), flow([changed]));
        expect(item['id']).toBe(21);
        expect(item['fallback_llm_config']).toBeNull();
    });

    it('sends each route target from the connection on the port slugified from its route code', () => {
        const target = (id: string, backendId: number) => ({ id, backendId }) as unknown as NodeModel;
        const connection = (sourceNodeId: string, sourcePortId: string, targetNodeId: string) =>
            ({ sourceNodeId, sourcePortId, targetNodeId }) as ConnectionModel;
        const node = load();
        const row = node.data.table.condition_groups[0];
        const rows: ConditionGroup[] = [
            { ...row, route_code: 'A ', next_node: null, order: 1 },
            { ...row, group_name: 'Plain', route_code: 'A', next_node: null, order: 2 },
            { ...row, group_name: 'Review', route_code: 'Needs  Review', next_node: null, order: 3 },
            // No route code: a connection on the name must not be taken.
            { ...row, group_name: 'Spam', route_code: null, next_node: null, order: 4 },
        ];
        const current = flow(
            [withRows(node, rows), target('padded', 5), target('plain', 6), target('review', 9), target('stray', 4)],
            [
                connection(node.id, `${node.id}_decision-route-a-`, 'padded'),
                connection(node.id, `${node.id}_decision-route-a`, 'plain'),
                connection(node.id, `${node.id}_decision-route-needs-review`, 'review'),
                connection(node.id, `${node.id}_decision-route-spam`, 'stray'),
            ]
        );

        const [item] = payloadFor(flow([]), { ...current, nodes: current.nodes.map(asNew(node.id)) });

        expect(
            (item['condition_groups'] as Record<string, unknown>[]).map((group) => [
                group['route_code'],
                group['next_node_id'],
            ])
        ).toEqual([
            ['A ', 5],
            ['A', 6],
            ['Needs  Review', 9],
            [null, null],
        ]);
    });

    it('round-trips a decision model entry unchanged, sends it whole when a question changes, and an LLM prompt as llm', () => {
        const decisionDto: GetClassificationDecisionTableNodeRequest = {
            ...DTO,
            prompt_configs: [
                {
                    id: 3,
                    prompt_key: 'company_check',
                    kind: 'decision',
                    decision_config: 7,
                    questions: { is_engineering: { type: 'noul', instructions: 'Engineering?' } },
                    input_map: { company: 'variables.company' },
                    prompt_text: '',
                    llm_config: null,
                    output_schema: {},
                    result_variable: 'company_check',
                    variable_mappings: {},
                },
            ],
        };
        const before = mapClassificationDecisionTableNodeToModel(decisionDto);
        const reloaded = mapClassificationDecisionTableNodeToModel(decisionDto);
        expect(getNodeDiff(flow([before]), flow([reloaded])).classificationDecisionTableNodes.toUpdate).toEqual([]);

        const questions = { is_engineering: { type: 'noul' as const, instructions: 'Is it an engineering firm?' } };
        const llmPrompt: PromptConfig = {
            prompt_text: 'Classify',
            llm_config: 2,
            output_schema: null,
            result_variable: 'category',
            variable_mappings: {},
        };
        const after = withPrompts(before, {
            company_check: { ...(before.data.table.prompts?.['company_check'] as PromptConfig), questions },
            classify: llmPrompt,
        });

        const [item] = payloadFor(flow([before]), flow([after]));
        const sent = item['prompt_configs'] as Record<string, unknown>[];

        expect(sent.find((prompt) => prompt['prompt_key'] === 'company_check')).toMatchObject({
            kind: 'decision',
            decision_config: 7,
            questions,
            input_map: { company: 'variables.company' },
        });
        expect(sent.find((prompt) => prompt['prompt_key'] === 'classify')).toMatchObject({
            kind: 'llm',
            decision_config: null,
            questions: {},
            input_map: {},
        });
    });
});

describe('classification decision table save: explanations and fallback LLM', () => {
    it('loads explanations from metadata, dropping malformed entries', () => {
        const node = mapClassificationDecisionTableNodeToModel({
            ...DTO,
            metadata: { explanations: { good: FIRST, bad: { text: 1 } } },
        });

        expect(node.explanations).toEqual({ good: FIRST });
    });

    it('is not dirty when a node never explained is compared with one with no explanations left', () => {
        const before: ClassificationDecisionTableNodeModel = { ...load(), explanations: undefined };
        const after: ClassificationDecisionTableNodeModel = { ...load(), explanations: {} };

        expect(getNodeDiff(flow([before]), flow([after])).classificationDecisionTableNodes.toUpdate).toEqual([]);
    });

    it('sends a node whose only change is a new explanation', () => {
        const before = load();
        const explanations = { 'node:pre': FIRST, 'rule:route:spam': SECOND, 'rule:name:new': FIRST };

        const [item] = payloadFor(flow([before]), flow([{ ...before, explanations }]));

        expect(item['id']).toBe(21);
    });

    it.each([
        { case: 'set', before: null, after: 5 },
        { case: 'changed', before: 7, after: 5 },
    ])('sends a node whose only change is a $case fallback LLM', ({ before, after }) => {
        const withFallback = (node: ClassificationDecisionTableNodeModel, fallbackLlmConfig: number | null) => ({
            ...node,
            data: { ...node.data, table: { ...node.data.table, fallback_llm_config: fallbackLlmConfig } },
        });
        const saved = withFallback(load(), before);

        const [item] = payloadFor(flow([saved]), flow([withFallback(saved, after)]));

        expect(item['id']).toBe(21);
        expect(item['fallback_llm_config']).toBe(after);
    });
});

describe('classification decision table load: decision model questions', () => {
    const DECISION_DTO: GetClassificationDecisionTableNodeRequest = {
        ...DTO,
        prompt_configs: [
            {
                id: 3,
                prompt_key: 'company_check',
                kind: 'decision',
                decision_config: 7,
                questions: { is_engineering: { type: 'noul', instructions: 'Engineering?' } },
                input_map: { company: 'variables.company' },
                prompt_text: '',
                llm_config: null,
                output_schema: {},
                result_variable: 'company_check',
                variable_mappings: {},
            },
        ],
    };

    it("loads questions and a choice question's options sorted by name, whatever order the server sent", () => {
        const node = mapClassificationDecisionTableNodeToModel({
            ...DECISION_DTO,
            prompt_configs: [
                {
                    ...DECISION_DTO.prompt_configs[0],
                    questions: {
                        b: { type: 'noul', instructions: 'B?' },
                        a: { type: 'choice', instructions: 'A?', criteria: { zeta: 'last', alpha: 'first' } },
                    },
                },
            ],
        });

        const questions = node.data.table.prompts?.['company_check'].questions ?? {};

        expect(Object.keys(questions)).toEqual(['a', 'b']);
        expect(Object.keys((questions['a'] as { criteria: Record<string, string> }).criteria)).toEqual([
            'alpha',
            'zeta',
        ]);
    });

    it('loads a choice question that came back without criteria instead of failing the whole flow', () => {
        const choiceWithoutCriteria = { type: 'choice', instructions: 'A?' } as unknown as DecisionQuestion;

        const node = mapClassificationDecisionTableNodeToModel({
            ...DECISION_DTO,
            prompt_configs: [{ ...DECISION_DTO.prompt_configs[0], questions: { a: choiceWithoutCriteria } }],
        });

        expect(node.data.table.prompts?.['company_check'].questions?.['a']).toMatchObject({ type: 'choice' });
    });

    it('keeps score levels in the order they were sent', () => {
        const node = mapClassificationDecisionTableNodeToModel({
            ...DECISION_DTO,
            prompt_configs: [
                {
                    ...DECISION_DTO.prompt_configs[0],
                    questions: { fit: { type: 'score', instructions: 'Fit?', criteria: ['low', 'mid', 'high'] } },
                },
            ],
        });

        expect(node.data.table.prompts?.['company_check'].questions?.['fit']).toEqual({
            type: 'score',
            instructions: 'Fit?',
            criteria: ['low', 'mid', 'high'],
        });
    });
});

function withRows(node: ClassificationDecisionTableNodeModel, rows: ConditionGroup[]) {
    return { ...node, data: { ...node.data, table: { ...node.data.table, condition_groups: rows } } };
}

function withPrompts(node: ClassificationDecisionTableNodeModel, prompts: Record<string, PromptConfig>) {
    return { ...node, data: { ...node.data, table: { ...node.data.table, prompts } } };
}

/** Marks the table as unsaved so it lands in `toCreate` and is always sent. */
function asNew(tableId: string) {
    return (node: NodeModel): NodeModel => (node.id === tableId ? ({ ...node, backendId: null } as NodeModel) : node);
}

describe('classification decision table save: Default LLM following the organization default', () => {
    const ON_DEFAULT = { default_llm_config: null, use_default_llm_config: true };
    const ON_CONFIG = { default_llm_config: 7, use_default_llm_config: false };

    it.each([
        { case: 'the default', loaded: ON_DEFAULT, sent: ON_DEFAULT },
        { case: 'a config', loaded: ON_CONFIG, sent: ON_CONFIG },
        {
            case: 'no flag (a server before the default)',
            loaded: { default_llm_config: 7 },
            sent: ON_CONFIG,
        },
    ])('sends back the Default LLM it loaded: $case', ({ loaded, sent }) => {
        const node = mapClassificationDecisionTableNodeToModel({ ...DTO, ...loaded });

        const [item] = payloadFor(flow([]), flow([{ ...node, backendId: null }]));

        expect(item).toMatchObject(sent);
    });

    it.each([
        { case: 'to the default', before: ON_CONFIG, after: ON_DEFAULT },
        { case: 'off the default', before: ON_DEFAULT, after: ON_CONFIG },
    ])('sends a node whose only change is its Default LLM switched $case', ({ before, after }) => {
        const saved = mapClassificationDecisionTableNodeToModel({ ...DTO, ...before });
        const edited = { ...saved, data: { ...saved.data, table: { ...saved.data.table, ...after } } };

        const [item] = payloadFor(flow([saved]), flow([edited]));

        expect(item).toMatchObject({ id: 21, ...after });
    });

    it('shows a version on the default and a canvas on a config as one changed Default LLM', () => {
        const context = {
            nodeKey: (canvasId: string | null) => canvasId,
            executionTimeoutLimits: TEST_EXECUTION_TIMEOUT_LIMITS,
            flowFilePath: () => null,
            canViewMembers: true,
        };
        const version = mapClassificationDecisionTableNodeToModel({ ...DTO, ...ON_DEFAULT });
        const canvas = mapClassificationDecisionTableNodeToModel({ ...DTO, ...ON_CONFIG });

        const changes = diffProjections(projectNode(canvas, context), projectNode(version, context));

        expect(changes.map(({ path, current, version: versionValue }) => ({ path, current, versionValue }))).toEqual([
            { path: 'default_llm_config', current: 7, versionValue: 'use-default' },
        ]);
    });
});
