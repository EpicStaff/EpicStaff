import { NodeType } from '@shared/models';

import { GraphVersionSnapshot } from '../../../../features/flows/models/graph-version-preview.model';
import { FlowModel } from '../../../core/models/flow.model';
import { GetKnowledgeRetrieverNodeRequest } from '../../../core/models/knowledge-retriever-node.model';
import { KeyValueNodeModel, NodeModel, PythonNodeModel } from '../../../core/models/node.model';
import {
    LIVE_AUTHORSHIP,
    LIVE_NODE_ID as ID,
    liveAgent,
    liveGraph,
    liveKeyValue,
    liveKnowledge,
    liveNote,
    livePython,
    liveStart,
    liveSubgraph,
    liveTask,
    liveTelegram,
    liveWebhook,
} from '../../testing/live-graph.fixture';
import {
    exported,
    liveGraphSnapshot,
    SNAPSHOT_AVAILABLE_FLOWS,
    SNAPSHOT_SECRETS_BY_NAME,
} from '../../testing/version-snapshot.fixture';
import { buildFlowModelFromGraphDto } from '../build-flow-model-from-graph-dto';
import {
    buildPreviewFlowModel,
    mapNodeAuthorshipToCanvas,
    mapSnapshotToGraphDto,
    SNAPSHOT_NODE_LIST_KEY,
    UnmappedGraphDtoNodeList,
} from './map-snapshot-to-graph-dto';
import { toLocalNaiveIso } from './snapshot-field-adapters';

const secretsByName = SNAPSHOT_SECRETS_BY_NAME;
const availableFlows = SNAPSHOT_AVAILABLE_FLOWS;
const snapshot = liveGraphSnapshot;

// Authorship is not exported: the preview leaves it unknown (null).
const authorshipFields = Object.keys(LIVE_AUTHORSHIP);

/** Canvas ids are random; replace each by its order of first appearance. DB columns and authorship are not exported. */
function comparable(flow: FlowModel): unknown {
    const uuidPattern = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g;
    const order = new Map<string, number>();
    const json = JSON.stringify(flow, (key, value: unknown) =>
        ['graph', 'created_at', 'updated_at', ...authorshipFields].includes(key) ? undefined : value
    ).replace(uuidPattern, (uuid) => {
        if (!order.has(uuid)) order.set(uuid, order.size);
        return `uuid-${order.get(uuid)}`;
    });
    return JSON.parse(json);
}

/**
 * A snapshot keeps member approvers as emails only (user ids differ between organizations), so the preview cannot
 * know their ids or names. The version diff compares members by email instead (build-flow-diff.spec.ts, "compares
 * Human approval members by email"); every other field of the node stays in the equality.
 */
function withoutMemberIdentity(flow: FlowModel): FlowModel {
    return {
        ...flow,
        nodes: flow.nodes.map((node) => {
            if (node.type !== NodeType.HUMAN_APPROVAL) return node;
            const data: Record<string, unknown> = { ...node.data };
            delete data['approver_user_ids'];
            delete data['approvers'];
            return { ...node, data } as unknown as NodeModel;
        }),
    };
}

function nodeWithSnapshotId(flow: FlowModel, snapshotIdToCanvasId: Map<number, string>, id: number): NodeModel {
    return flow.nodes.find((node) => node.id === snapshotIdToCanvasId.get(id))!;
}

describe('mapSnapshotToGraphDto', () => {
    it('leaves the graph and every node unattributed, since the export carries no authorship', () => {
        const graphDto = mapSnapshotToGraphDto(snapshot, secretsByName);

        expect(graphDto).toMatchObject({ created_by: null, last_edited_by: null, last_edited_at: null });
        for (const node of snapshot.nodes) {
            const [item] = graphDto[SNAPSHOT_NODE_LIST_KEY[node.node_type]] as object[];
            expect(item).toMatchObject({ created_by: null, last_edited_by: null, last_edited_at: null });
        }
    });

    it('reports no missed run for a schedule, since a preview never runs', () => {
        const graphDto = mapSnapshotToGraphDto(snapshot, secretsByName);

        const [schedule] = graphDto.schedule_trigger_node_list;
        expect(schedule.schedule).toHaveProperty('missed_run_at', null);
    });

    it('gives a node of an old version without a uuid a null one', () => {
        const withoutUuids: GraphVersionSnapshot = {
            ...snapshot,
            nodes: snapshot.nodes.map((node) => {
                const copy = { ...node };
                delete copy.uuid;
                return copy;
            }),
        };

        const graphDto = mapSnapshotToGraphDto(withoutUuids, secretsByName);

        for (const node of withoutUuids.nodes) {
            const [item] = graphDto[SNAPSHOT_NODE_LIST_KEY[node.node_type]] as { uuid: string | null }[];
            expect(item.uuid).toBeNull();
        }
    });
});

describe('buildPreviewFlowModel', () => {
    it('equals the live loader result for the same graph, for every node type (ignoring canvas ids)', () => {
        const fixtureTypes = liveGraphSnapshot.nodes.map((node) => node.node_type).sort();
        expect(Object.keys(SNAPSHOT_NODE_LIST_KEY).sort()).toEqual(fixtureTypes);
        expectTypeOf<UnmappedGraphDtoNodeList>().toBeNever();

        const { flow } = buildPreviewFlowModel(liveGraphSnapshot, secretsByName, availableFlows);
        const liveFlow = buildFlowModelFromGraphDto(liveGraph, availableFlows);
        const detachedLiveFlow = { ...liveFlow, nodes: liveFlow.nodes.map((node) => ({ ...node, backendId: null })) };

        expect(comparable(withoutMemberIdentity(flow))).toEqual(comparable(withoutMemberIdentity(detachedLiveFlow)));
    });

    const { flow, snapshotIdToCanvasId } = buildPreviewFlowModel(snapshot, secretsByName, availableFlows);

    it('detaches every node from the backend and maps every snapshot id to a canvas node', () => {
        expect(flow.nodes.every((node) => node.backendId === null)).toBe(true);
        expect([...snapshotIdToCanvasId.keys()].sort((a, b) => a - b)).toEqual(Object.values(ID));
        expect(new Set(snapshotIdToCanvasId.values())).toEqual(new Set(flow.nodes.map((node) => node.id)));
    });

    it('keeps a node whose dependency the backend nulled', () => {
        const orphaned: GraphVersionSnapshot = {
            nodes: [exported('SubgraphNode', { ...liveSubgraph, subgraph: null })],
        };
        const result = buildPreviewFlowModel(orphaned, secretsByName, availableFlows);

        const subgraph = result.flow.nodes.find((node) => node.type === NodeType.SUBGRAPH);
        expect(subgraph?.isBlocked).toBe(true);
        expect(nodeWithSnapshotId(flow, snapshotIdToCanvasId, ID.agent).data).toMatchObject({ agent_definition: null });
    });

    it('keeps the execution timeout of python code, and leaves it out for versions saved without one', () => {
        const timed: GraphVersionSnapshot = {
            nodes: [
                exported('PythonNode', {
                    ...livePython,
                    python_code: { code: 'def main(): pass', entrypoint: 'main', libraries: '', execution_timeout: 90 },
                }),
            ],
        };
        const pythonCodeOf = (version: GraphVersionSnapshot): PythonNodeModel['data'] =>
            (
                buildPreviewFlowModel(version, secretsByName, availableFlows).flow.nodes.find(
                    (node) => node.type === NodeType.PYTHON
                ) as PythonNodeModel
            ).data;

        expect(pythonCodeOf(timed).execution_timeout).toBe(90);
        expect(
            (nodeWithSnapshotId(flow, snapshotIdToCanvasId, ID.python) as PythonNodeModel).data.execution_timeout
        ).toBeUndefined();
    });

    it.each([
        { kind: 'the venv of python code', code: { venv: 4 }, venvId: 4 },
        { kind: 'no venv for code without one', code: { venv: null }, venvId: null },
    ])('keeps $kind', ({ code, venvId }) => {
        const version: GraphVersionSnapshot = {
            nodes: [
                exported('PythonNode', {
                    ...livePython,
                    python_code: { code: 'def main(): pass', entrypoint: 'main', ...code },
                }),
            ],
        };
        const python = buildPreviewFlowModel(version, secretsByName, availableFlows).flow.nodes.find(
            (node) => node.type === NodeType.PYTHON
        ) as PythonNodeModel;

        expect(python.data.venv_id).toBe(venvId);
    });

    it('fills the defaults of a version saved before newer fields existed', () => {
        const legacy: GraphVersionSnapshot = {
            nodes: [
                exported('KnowledgeNode', { ...liveKnowledge, continue_on_search_error: undefined }),
                exported('WebhookTriggerNode', {
                    ...liveWebhook,
                    test_payload: undefined,
                    python_code: { code: 'def main(): pass', entrypoint: 'main', libraries: '' },
                }),
                exported('TelegramTriggerNode', { ...liveTelegram, test_payload: undefined }),
                // Saved before venvs: its libraries are not read, and it runs in no venv.
                exported('PythonNode', {
                    ...livePython,
                    python_code: { code: 'def main(): pass', entrypoint: 'main', libraries: 'requests pandas' },
                }),
            ],
        };
        const { nodes } = buildPreviewFlowModel(legacy, secretsByName, availableFlows).flow;
        const ofType = (type: NodeType): NodeModel => nodes.find((node) => node.type === type)!;

        expect(
            (ofType(NodeType.KNOWLEDGE_RETRIEVER).data as GetKnowledgeRetrieverNodeRequest).continue_on_search_error
        ).toBe(false);
        expect((ofType(NodeType.WEBHOOK_TRIGGER).data as { test_payload: unknown }).test_payload).toEqual({});
        expect((ofType(NodeType.TELEGRAM_TRIGGER).data as { test_payload: unknown }).test_payload).toEqual({});
        const python = ofType(NodeType.PYTHON) as PythonNodeModel;
        expect(python.data.venv_id).toBeNull();
        expect(python.data).not.toHaveProperty('libraries');
    });
});

describe('mapNodeAuthorshipToCanvas', () => {
    const grace = { id: 9, display_name: 'Grace Hopper', avatar_url: null };
    const recorded = {
        created_by: grace,
        created_at: '2026-03-12T13:28:23Z',
        last_edited_by: null,
        last_edited_at: '2026-04-01T09:05:00Z',
    };
    const snapshotIdToCanvasId = new Map([
        [1, 'start-canvas-id'],
        [2, 'python-canvas-id'],
    ]);

    it('re-keys the recorded authorship from snapshot node ids to canvas node ids', () => {
        expect(mapNodeAuthorshipToCanvas({ '2': recorded }, snapshotIdToCanvasId)).toEqual(
            new Map([['python-canvas-id', recorded]])
        );
    });

    it('drops an entry whose node is not on the canvas', () => {
        expect(mapNodeAuthorshipToCanvas({ '3': recorded }, snapshotIdToCanvasId)).toEqual(new Map());
    });

    it('keeps only the four authorship fields', () => {
        const withExtra = { ...recorded, node_name: 'Python' } as typeof recorded;

        expect(mapNodeAuthorshipToCanvas({ '2': withExtra }, snapshotIdToCanvasId).get('python-canvas-id')).toEqual(
            recorded
        );
    });
});

describe('buildPreviewFlowModel (node numbers)', () => {
    // A version keeps the numbers its nodes had in the source graph, gaps included, and restoring
    // it keeps them too, so the preview shows the stored numbers as they are.
    const version: GraphVersionSnapshot = {
        nodes: [
            exported('StartNode', liveStart),
            exported('PythonNode', {
                ...livePython,
                node_number: 5,
                python_code: { code: 'def main(): pass', entrypoint: 'main', libraries: '' },
            }),
            exported('TaskNode', { ...liveTask, node_number: 1, inline_surface: null }),
            exported('AgentNode', { ...liveAgent, node_number: 4 }),
            exported('GraphNote', liveNote),
        ],
    };
    const numberOf = (snapshot: GraphVersionSnapshot, id: number): number | undefined => {
        const { flow, snapshotIdToCanvasId } = buildPreviewFlowModel(snapshot, secretsByName, availableFlows);
        return nodeWithSnapshotId(flow, snapshotIdToCanvasId, id).nodeNumber;
    };

    it('keeps the stored numbers #1, #4 and #5, gaps included', () => {
        expect(numberOf(version, ID.task)).toBe(1);
        expect(numberOf(version, ID.agent)).toBe(4);
        expect(numberOf(version, ID.python)).toBe(5);
    });

    it('leaves Start and Note unnumbered', () => {
        expect(numberOf(version, ID.start)).toBeUndefined();
        expect(numberOf(version, ID.note)).toBeUndefined();
    });

    it.each([1, 1_000_000])('shows the boundary number %s as stored', (stored) => {
        const boundary: GraphVersionSnapshot = {
            nodes: [exported('TaskNode', { ...liveTask, node_number: stored, inline_surface: null })],
        };

        expect(numberOf(boundary, ID.task)).toBe(stored);
    });

    it.each([0, -1, 1_000_001, 4.5, null])('does not show the unusable stored number %s as stored', (stored) => {
        const unusable: GraphVersionSnapshot = {
            nodes: [exported('TaskNode', { ...liveTask, node_number: stored, inline_surface: null })],
        };
        const [adaptedTask] = mapSnapshotToGraphDto(unusable, secretsByName).task_node_list ?? [];

        expect(adaptedTask.node_number).toBeNull();
        expect(numberOf(unusable, ID.task)).not.toBe(stored);
    });

    it('sets the counter floor to the highest usable stored number', () => {
        expect(mapSnapshotToGraphDto(version, secretsByName).node_number_seq).toBe(5);
    });

    it('ignores an unusable stored number when setting the counter floor', () => {
        const withUnusable: GraphVersionSnapshot = {
            nodes: [
                exported('TaskNode', { ...liveTask, node_number: 2, inline_surface: null }),
                exported('AgentNode', { ...liveAgent, node_number: 1_000_001 }),
            ],
        };

        expect(mapSnapshotToGraphDto(withUnusable, secretsByName).node_number_seq).toBe(2);
    });
});

describe('buildPreviewFlowModel (key-value nodes)', () => {
    it('shows a node whose table is gone with no table selected', () => {
        const orphaned: GraphVersionSnapshot = {
            // The backend found no table to re-bind the stored name to.
            nodes: [exported('KeyValueNode', { ...liveKeyValue, key_value_table: null, key_value_table_name: 'Gone' })],
        };
        const { flow } = buildPreviewFlowModel(orphaned, secretsByName, availableFlows);

        const keyValue = flow.nodes.find((node) => node.type === NodeType.KEY_VALUE) as KeyValueNodeModel;
        expect(keyValue.data).toEqual({ key_value_table: null, mode: 'write', entries: liveKeyValue.entries });
    });
});

// Expected values were produced by the backend helper itself —
// ScheduleTriggerValidator.format_utc_to_local_naive_iso, run via `make django-manage` — so the
// frontend port stays pinned to it.
describe('toLocalNaiveIso (schedule datetimes)', () => {
    it.each([
        ['Europe/Kyiv summer', '2026-07-01T09:00:00Z', 'Europe/Kyiv', '2026-07-01T12:00:00'],
        ['Europe/Kyiv winter', '2026-01-15T10:00:00Z', 'Europe/Kyiv', '2026-01-15T12:00:00'],
        ['UTC', '2026-07-01T09:00:00Z', 'UTC', '2026-07-01T09:00:00'],
        ['DST start, before the jump', '2026-03-29T00:30:00Z', 'Europe/Kyiv', '2026-03-29T02:30:00'],
        ['DST start, at the jump', '2026-03-29T01:00:00Z', 'Europe/Kyiv', '2026-03-29T04:00:00'],
        ['DST end, repeated hour', '2026-10-25T01:30:00Z', 'Europe/Kyiv', '2026-10-25T03:30:00'],
        ['non-Z offset', '2026-07-01T12:00:00+03:00', 'America/New_York', '2026-07-01T05:00:00'],
        ['fractional seconds', '2026-07-01T09:00:00.250000Z', 'Europe/Kyiv', '2026-07-01T12:00:00.250000'],
        ['unknown zone falls back to UTC', '2026-07-01T09:00:00Z', 'Not/AZone', '2026-07-01T09:00:00'],
    ])('%s', (_case, isoDateTime, timeZone, expected) => {
        expect(toLocalNaiveIso(isoDateTime, timeZone)).toBe(expected);
    });
});
