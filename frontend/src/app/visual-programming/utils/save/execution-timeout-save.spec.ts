import { NodeType } from '@shared/models';

import { GraphDto } from '../../../features/flows/models/graph.model';
import { FlowModel } from '../../core/models/flow.model';
import {
    ClassificationDecisionTableNodeModel,
    NodeModel,
    PythonNodeModel,
    WebhookTriggerNodeModel,
} from '../../core/models/node.model';
import { buildFlowModelFromGraphDto } from '../load/build-flow-model-from-graph-dto';
import { liveClassificationTable, liveGraph, livePython, liveWebhook } from '../testing/live-graph.fixture';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from './diff';
import { buildBulkSavePayload } from './payload';

const STORED_SECONDS = 90;
const EDITED_SECONDS = 300;

/** One python code of a node: where the flow model keeps its timeout and where the bulk save sends it. */
interface TimedCodeCase {
    name: string;
    type: NodeType;
    listKey: keyof GraphDto & string;
    withTimeout(node: NodeModel, seconds: number): NodeModel;
    sentTimeout(item: Record<string, unknown>): unknown;
}

const POST_CODE = { code: 'def main(): return 1', entrypoint: 'main', libraries: [], global_kwargs: {}, secrets: [] };

function cdtWithComputation(node: NodeModel, key: 'pre_computation' | 'post_computation', seconds: number): NodeModel {
    const table = (node as ClassificationDecisionTableNodeModel).data.table;
    return {
        ...node,
        data: {
            ...(node as ClassificationDecisionTableNodeModel).data,
            table: { ...table, [key]: { ...table[key], execution_timeout: seconds } },
        },
    } as NodeModel;
}

const CASES: TimedCodeCase[] = [
    {
        name: 'Python node code',
        type: NodeType.PYTHON,
        listKey: 'python_node_list',
        withTimeout: (node, seconds) =>
            ({ ...node, data: { ...(node as PythonNodeModel).data, execution_timeout: seconds } }) as NodeModel,
        sentTimeout: (item) => (item['python_code'] as Record<string, unknown>)['execution_timeout'],
    },
    {
        name: 'Webhook trigger code',
        type: NodeType.WEBHOOK_TRIGGER,
        listKey: 'webhook_trigger_node_list',
        withTimeout: (node, seconds) => {
            const data = (node as WebhookTriggerNodeModel).data;
            return {
                ...node,
                data: { ...data, python_code: { ...data.python_code, execution_timeout: seconds } },
            } as NodeModel;
        },
        sentTimeout: (item) => (item['python_code'] as Record<string, unknown>)['execution_timeout'],
    },
    {
        name: 'classification table pre-computation',
        type: NodeType.CLASSIFICATION_TABLE,
        listKey: 'classification_decision_table_node_list',
        withTimeout: (node, seconds) => cdtWithComputation(node, 'pre_computation', seconds),
        sentTimeout: (item) => (item['pre_python_code'] as Record<string, unknown>)['execution_timeout'],
    },
    {
        name: 'classification table post-computation',
        type: NodeType.CLASSIFICATION_TABLE,
        listKey: 'classification_decision_table_node_list',
        withTimeout: (node, seconds) => cdtWithComputation(node, 'post_computation', seconds),
        sentTimeout: (item) => (item['post_python_code'] as Record<string, unknown>)['execution_timeout'],
    },
];

/** The live graph with every code above stored with `seconds` (or without a timeout). */
function storedGraph(seconds: number | undefined): GraphDto {
    return {
        ...liveGraph,
        python_node_list: [{ ...livePython, python_code: { ...livePython.python_code, execution_timeout: seconds } }],
        webhook_trigger_node_list: [
            { ...liveWebhook, python_code: { ...liveWebhook.python_code, execution_timeout: seconds } },
        ],
        classification_decision_table_node_list: [
            {
                ...liveClassificationTable,
                pre_python_code: { ...liveClassificationTable.pre_python_code!, execution_timeout: seconds },
                post_python_code: { ...POST_CODE, execution_timeout: seconds },
            },
        ],
    };
}

function load(graph: GraphDto): FlowModel {
    return buildFlowModelFromGraphDto(graph, [{ id: 99 }]);
}

function editedAll(flow: FlowModel, seconds: number): FlowModel {
    return CASES.reduce<FlowModel>(
        (current, testCase) => ({
            ...current,
            nodes: current.nodes.map((node) =>
                node.type === testCase.type ? testCase.withTimeout(node, seconds) : node
            ),
        }),
        flow
    );
}

function bulkSavePayload(previous: FlowModel, current: FlowModel): Record<string, unknown> {
    const idMap = buildUuidToBackendIdMap(current.nodes);
    return buildBulkSavePayload(
        liveGraph.id,
        getNodeDiff(previous, current),
        getConnectionDiff(previous, current, idMap),
        current,
        idMap,
        liveGraph.save_version,
        previous
    );
}

describe('execution timeout of python code in nodes', () => {
    it('sends the edited timeout of every python code on an updated node', () => {
        const timedFlow = load(storedGraph(STORED_SECONDS));

        const payload = bulkSavePayload(timedFlow, editedAll(timedFlow, EDITED_SECONDS));

        const sent = CASES.map((testCase) => {
            const [item] = payload[testCase.listKey] as Record<string, unknown>[];
            return [testCase.name, item['id'], testCase.sentTimeout(item)];
        });
        expect(sent).toEqual([
            ['Python node code', livePython.id, EDITED_SECONDS],
            ['Webhook trigger code', liveWebhook.id, EDITED_SECONDS],
            ['classification table pre-computation', liveClassificationTable.id, EDITED_SECONDS],
            ['classification table post-computation', liveClassificationTable.id, EDITED_SECONDS],
        ]);
    });

    it('sends the timeout of every python code on a new node', () => {
        const payload = bulkSavePayload(
            { nodes: [], connections: [], storageFilePermissions: [] },
            load(storedGraph(STORED_SECONDS))
        );

        const sent = CASES.map((testCase) => [
            testCase.name,
            (payload[testCase.listKey] as Record<string, unknown>[]).map((item) => testCase.sentTimeout(item)),
        ]);
        expect(sent).toEqual([
            ['Python node code', [STORED_SECONDS]],
            ['Webhook trigger code', [STORED_SECONDS]],
            ['classification table pre-computation', [STORED_SECONDS]],
            ['classification table post-computation', [STORED_SECONDS]],
        ]);
    });

    it('sends no timeout for a code without one, so the backend applies its default', () => {
        const payload = bulkSavePayload(
            { nodes: [], connections: [], storageFilePermissions: [] },
            load(storedGraph(undefined))
        );

        const sent = CASES.map((testCase) => {
            const [item] = payload[testCase.listKey] as Record<string, unknown>[];
            return [testCase.name, testCase.sentTimeout(JSON.parse(JSON.stringify(item)) as Record<string, unknown>)];
        });
        expect(sent).toEqual([
            ['Python node code', undefined],
            ['Webhook trigger code', undefined],
            ['classification table pre-computation', undefined],
            ['classification table post-computation', undefined],
        ]);
    });
});
