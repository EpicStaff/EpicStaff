import { AuthorshipFields } from '@shared/models';

import { GetGraphLightRequest, GraphDto } from '../../../../features/flows/models/graph.model';
import {
    GraphVersionSnapshot,
    SnapshotNode,
    SnapshotNodeAuthorship,
    SnapshotNodeType,
    SnapshotSecretDeclarations,
} from '../../../../features/flows/models/graph-version-preview.model';
import { usableNodeNumberOrNull } from '../../../core/helpers/node-number.util';
import { FlowModel } from '../../../core/models/flow.model';
import { FlowFilePermission } from '../../../core/models/flow-files.model';
import { NodeIdentityDto } from '../../../core/models/node-identity.model';
import { buildFlowModelFromGraphDto } from '../build-flow-model-from-graph-dto';
import {
    buildScheduleBlock,
    resolveDeclaredSecrets,
    resolveSecretIdByName,
    toLiveClassificationPythonCode,
    toLiveInlineSurface,
    toLivePythonCode,
    toLiveSearchConfigs,
} from './snapshot-field-adapters';

/** Every GraphDto key that holds a list of nodes. */
type GraphDtoNodeListKey = Extract<keyof GraphDto, `${string}_node_list` | 'graph_note_list'>;

/**
 * Which GraphDto list each exported node type belongs to. `satisfies` makes a snapshot type
 * without a list a build error; `UnmappedGraphDtoNodeList` below does the same for a list
 * without a snapshot type.
 */
export const SNAPSHOT_NODE_LIST_KEY = {
    StartNode: 'start_node_list',
    EndNode: 'end_node_list',
    GraphNote: 'graph_note_list',
    PythonNode: 'python_node_list',
    TaskNode: 'task_node_list',
    AgentNode: 'agent_node_list',
    FileExtractorNode: 'file_extractor_node_list',
    AudioTranscriptionNode: 'audio_transcription_node_list',
    SubgraphNode: 'subgraph_node_list',
    WebhookTriggerNode: 'webhook_trigger_node_list',
    TelegramTriggerNode: 'telegram_trigger_node_list',
    ScheduleTriggerNode: 'schedule_trigger_node_list',
    DecisionTableNode: 'decision_table_node_list',
    ClassificationDecisionTableNode: 'classification_decision_table_node_list',
    KnowledgeNode: 'knowledge_node_list',
    KeyValueNode: 'key_value_node_list',
    HumanApprovalNode: 'human_approval_node_list',
} as const satisfies Record<SnapshotNodeType, GraphDtoNodeListKey>;

type AssertNever<T extends never> = T;
/**
 * Must stay `never`: every GraphDto node list has to be filled by some snapshot type. A new
 * node list without a matching SNAPSHOT_NODE_LIST_KEY entry fails to compile here.
 */
export type UnmappedGraphDtoNodeList = AssertNever<
    Exclude<GraphDtoNodeListKey, (typeof SNAPSHOT_NODE_LIST_KEY)[SnapshotNodeType]>
>;

type SnapshotNodeOfType<TNodeType extends SnapshotNodeType> = Extract<SnapshotNode, { node_type: TNodeType }>;
type NodeListItem<TKey extends GraphDtoNodeListKey> = NonNullable<GraphDto[TKey]>[number];

interface AdapterContext {
    secretsByName: ReadonlyMap<string, number>;
    secretDeclarations: SnapshotSecretDeclarations | undefined;
}

/** Authorship and the node uuid are added to every node in `adaptNode`, so an adapter leaves them out. */
type SnapshotNodeAdapters = {
    [TNodeType in SnapshotNodeType]: (
        node: SnapshotNodeOfType<TNodeType>,
        context: AdapterContext
    ) => Omit<NodeListItem<(typeof SNAPSHOT_NODE_LIST_KEY)[TNodeType]>, keyof AuthorshipFields | keyof NodeIdentityDto>;
};

/**
 * The export omits `graph`, `created_at` and `updated_at`; the load mappers never read them.
 * Foreign keys the backend nulled for a missing dependency (subgraph, webhook trigger, agent
 * definition, LLM config, …) are passed through as null — the node is kept.
 */
const NOT_PERSISTED = { graph: 0, created_at: '', updated_at: '' } as const;

/**
 * The export carries no authorship (backend import/export serializers exclude it): author and last edit are unknown
 * on the rows. The preview reads what the version recorded from the response's `node_authorship` instead
 * ({@link mapNodeAuthorshipToCanvas}).
 */
const NO_AUTHORSHIP: AuthorshipFields = { created_by: null, last_edited_by: null, last_edited_at: null };

const SNAPSHOT_NODE_ADAPTERS: SnapshotNodeAdapters = {
    StartNode: (node) => ({ ...node, ...NOT_PERSISTED }),
    EndNode: (node) => ({ ...node, ...NOT_PERSISTED }),
    GraphNote: (node) => ({ ...node, ...NOT_PERSISTED }),
    PythonNode: (node, context) => ({
        ...node,
        ...NOT_PERSISTED,
        python_code: toLivePythonCode(node.python_code, declaredSecrets(node.id, 'python_code', context)),
    }),
    TaskNode: (node) => ({
        ...node,
        ...NOT_PERSISTED,
        inline_surface: toLiveInlineSurface(node.inline_surface),
    }),
    AgentNode: (node) => ({
        ...node,
        ...NOT_PERSISTED,
        inline_surface: toLiveInlineSurface(node.inline_surface),
    }),
    FileExtractorNode: (node) => ({ ...node, ...NOT_PERSISTED }),
    AudioTranscriptionNode: (node) => ({ ...node, ...NOT_PERSISTED }),
    SubgraphNode: (node) => ({ ...node, ...NOT_PERSISTED }),
    WebhookTriggerNode: (node, context) => ({
        ...node,
        ...NOT_PERSISTED,
        webhook_trigger_path: '',
        webhook_trigger: node.webhook_trigger,
        test_payload: node.test_payload ?? {},
        python_code: toLivePythonCode(node.python_code, declaredSecrets(node.id, 'python_code', context)),
    }),
    TelegramTriggerNode: (node, context) => ({
        ...node,
        ...NOT_PERSISTED,
        webhook_trigger: node.webhook_trigger,
        test_payload: node.test_payload ?? {},
        telegram_bot_api_key_secret_id: resolveSecretIdByName(
            context.secretDeclarations?.telegram?.[String(node.id)],
            context.secretsByName
        ),
    }),
    ScheduleTriggerNode: (node) => ({
        id: node.id,
        node_name: node.node_name,
        node_number: node.node_number,
        metadata: node.metadata,
        is_active: node.is_active,
        current_runs: node.current_runs ?? 0,
        content_hash: '',
        schedule: buildScheduleBlock(node),
        ...NOT_PERSISTED,
    }),
    DecisionTableNode: (node) => ({ ...node, ...NOT_PERSISTED }),
    ClassificationDecisionTableNode: (node, context) => ({
        ...node,
        ...NOT_PERSISTED,
        pre_python_code: toLiveClassificationPythonCode(
            node.pre_python_code,
            declaredSecrets(node.id, 'pre_python_code', context)
        ),
        post_python_code: toLiveClassificationPythonCode(
            node.post_python_code,
            declaredSecrets(node.id, 'post_python_code', context)
        ),
    }),
    KnowledgeNode: (node) => ({
        id: node.id,
        node_name: node.node_name,
        node_number: node.node_number,
        metadata: node.metadata,
        input_map: node.input_map ?? {},
        output_variable_path: node.output_variable_path,
        source_collection: node.source_collection,
        query: node.query,
        search_method: node.search_method,
        rag_type: node.rag_type,
        rag_id: node.rag_id,
        continue_on_search_error: node.continue_on_search_error ?? false,
        search_configs: toLiveSearchConfigs(node),
        content_hash: null,
        ...NOT_PERSISTED,
    }),
    // The backend already re-bound `key_value_table` as a restore would (null when the table is gone);
    // `key_value_table_name`, the stored name it re-bound from, is not part of the live shape.
    KeyValueNode: (node) => ({
        id: node.id,
        node_name: node.node_name,
        node_number: node.node_number,
        metadata: node.metadata,
        input_map: node.input_map,
        output_variable_path: node.output_variable_path,
        key_value_table: node.key_value_table,
        mode: node.mode,
        entries: node.entries,
        ...NOT_PERSISTED,
    }),
    // The members are known by email only, so they show by email and have no id. A reader who may not view members
    // gets `null` emails: they count, nothing more.
    HumanApprovalNode: ({ approver_member_emails, ...node }) => ({
        ...node,
        ...NOT_PERSISTED,
        approver_user_ids: [],
        approvers: (approver_member_emails ?? []).map((email) => ({ id: null, name: email ?? '', email: email ?? '' })),
    }),
};

/**
 * Turns a stored version snapshot (export format) into the live GraphDto shape, so the preview
 * goes through exactly the same loaders as the live canvas. Pure: `secretsByName` (the
 * declared names the backend resolved, the preview's `resolved_secrets`) is passed in. Node types this build does not know are skipped.
 */
export function mapSnapshotToGraphDto(
    snapshot: GraphVersionSnapshot,
    secretsByName: ReadonlyMap<string, number>
): GraphDto {
    const context: AdapterContext = { secretsByName, secretDeclarations: snapshot.secret_declarations };
    const nodeLists = emptyNodeLists();
    const knownNodes = (snapshot.nodes ?? []).filter((node) => Object.hasOwn(SNAPSHOT_NODE_ADAPTERS, node.node_type));

    for (const node of knownNodes) {
        (nodeLists[SNAPSHOT_NODE_LIST_KEY[node.node_type]] as unknown[]).push(adaptNode(node, context));
    }

    return {
        // The snapshot is not a persisted graph: its identity and creation time are placeholders the
        // loaders never read, and it is unattributed like its nodes.
        id: 0,
        uuid: '',
        name: '',
        description: '',
        save_version: 0,
        node_number_seq: highestStoredNodeNumber(knownNodes),
        created_at: '',
        ...NO_AUTHORSHIP,
        metadata: (snapshot.metadata ?? {}) as unknown as FlowModel,
        ...nodeLists,
        edge_list: (snapshot.edge_list ?? []).map((edge) => ({ ...edge, graph: 0 })),
        storage_file_permissions: snapshot.storage_file_permissions ?? [],
    };
}

/**
 * The canvas model for a version preview: snapshot → GraphDto → the live post-load pipeline, then
 * every node is detached from the backend (`backendId: null`) so no panel fetches or polls live
 * data. `snapshotIdToCanvasId` maps snapshot node ids to canvas node ids (for warnings that point
 * at a node). `storedFlowFiles` are the version's Flow files as stored: `null` for a version that
 * stored none, which a restore leaves the flow's rows and picks untouched for (the canvas then has
 * no rows); an empty list for a version without rows.
 */
export function buildPreviewFlowModel(
    snapshot: GraphVersionSnapshot,
    secretsByName: ReadonlyMap<string, number>,
    availableFlows: readonly Pick<GetGraphLightRequest, 'id'>[]
): { flow: FlowModel; snapshotIdToCanvasId: Map<number, string>; storedFlowFiles: FlowFilePermission[] | null } {
    const loadedFlow = buildFlowModelFromGraphDto(mapSnapshotToGraphDto(snapshot, secretsByName), availableFlows);

    const snapshotIdToCanvasId = new Map<number, string>();
    for (const node of loadedFlow.nodes) {
        if (node.backendId !== null) snapshotIdToCanvasId.set(node.backendId, node.id);
    }

    return {
        flow: { ...loadedFlow, nodes: loadedFlow.nodes.map((node) => ({ ...node, backendId: null })) },
        snapshotIdToCanvasId,
        storedFlowFiles: snapshot.storage_file_permissions ?? null,
    };
}

/**
 * The version's recorded node authorship (keyed by snapshot node id) re-keyed by canvas node id, for the preview's
 * node details. Only the four authorship fields are kept; a node without a canvas counterpart (skipped while
 * loading) is dropped.
 */
export function mapNodeAuthorshipToCanvas(
    nodeAuthorship: Readonly<Record<string, SnapshotNodeAuthorship>>,
    snapshotIdToCanvasId: ReadonlyMap<number, string>
): Map<string, SnapshotNodeAuthorship> {
    const authorshipByNodeId = new Map<string, SnapshotNodeAuthorship>();
    for (const [snapshotNodeId, authorship] of Object.entries(nodeAuthorship)) {
        const nodeId = snapshotIdToCanvasId.get(Number(snapshotNodeId));
        if (nodeId === undefined) continue;
        authorshipByNodeId.set(nodeId, {
            created_by: authorship.created_by ?? null,
            created_at: authorship.created_at ?? null,
            last_edited_by: authorship.last_edited_by ?? null,
            last_edited_at: authorship.last_edited_at ?? null,
        });
    }
    return authorshipByNodeId;
}

function adaptNode(node: SnapshotNode, context: AdapterContext): unknown {
    const adapter = SNAPSHOT_NODE_ADAPTERS[node.node_type] as (node: SnapshotNode, context: AdapterContext) => object;
    const identity: NodeIdentityDto = { uuid: node.uuid ?? null };
    const adapted = { ...adapter(node, context), ...identity, ...NO_AUTHORSHIP };
    return 'node_number' in adapted
        ? { ...adapted, node_number: usableNodeNumberOrNull(adapted.node_number) }
        : adapted;
}

/**
 * The preview's counter floor: the highest usable number the version stores. A restore keeps the usable
 * stored numbers and never lowers the counter, so the live counter can only be higher.
 */
function highestStoredNodeNumber(nodes: readonly SnapshotNode[]): number {
    const storedNumbers = nodes.flatMap((node) => {
        const storedNumber = 'node_number' in node ? usableNodeNumberOrNull(node.node_number) : null;
        return storedNumber === null ? [] : [storedNumber];
    });
    return Math.max(0, ...storedNumbers);
}

function emptyNodeLists(): { [TKey in GraphDtoNodeListKey]-?: NonNullable<GraphDto[TKey]> } {
    return {
        start_node_list: [],
        end_node_list: [],
        graph_note_list: [],
        python_node_list: [],
        task_node_list: [],
        agent_node_list: [],
        file_extractor_node_list: [],
        audio_transcription_node_list: [],
        subgraph_node_list: [],
        webhook_trigger_node_list: [],
        telegram_trigger_node_list: [],
        schedule_trigger_node_list: [],
        decision_table_node_list: [],
        classification_decision_table_node_list: [],
        knowledge_node_list: [],
        key_value_node_list: [],
        human_approval_node_list: [],
    };
}

function declaredSecrets(nodeId: number, codeField: string, context: AdapterContext) {
    return resolveDeclaredSecrets(
        context.secretDeclarations?.nodes?.[String(nodeId)]?.[codeField],
        context.secretsByName
    );
}
