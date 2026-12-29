import { NodeType } from '@shared/models';

import { DEFAULT_KEY_VALUE_MODE, MISSING_END_OUTPUT_MAP } from '../../core/constants/default-node-data';
import { humanApprovalRouteTargets } from '../../core/helpers/human-approval-routes.util';
import { sortedStorageFilePicks, storageFilePicksPayload } from '../../core/helpers/node-storage-access.util';
import { CdtSection, normalizeCdtSectionColor } from '../../core/models/cdt-section.model';
import { PromptConfig } from '../../core/models/classification-decision-table.model';
import { ConnectionModel } from '../../core/models/connection.model';
import { FlowModel } from '../../core/models/flow.model';
import {
    AgentNodeModel,
    AudioToTextNodeModel,
    ClassificationDecisionTableNodeModel,
    DecisionTableNodeModel,
    EndNodeModel,
    FileExtractorNodeModel,
    GraphNoteModel,
    HumanApprovalNodeModel,
    KeyValueNodeModel,
    KnowledgeRetrieverNodeModel,
    NodeModel,
    PythonNodeModel,
    ScheduleTriggerNodeModel,
    StartNodeModel,
    SubGraphNodeModel,
    TaskNodeModel,
    TelegramTriggerNodeModel,
    WebhookTriggerNodeModel,
} from '../../core/models/node.model';
import { toStoredCdtExplanations } from '../cdt-explanations';
import { hasPersistedWaypoints, hasStoredWaypoints, waypointsChanged } from './edge-waypoints.helpers';
import { toNodeMetadata, toNoteMetadata } from './metadata';
import { ConnectionDiff, NodeDiff, NodeDiffByType } from './types';

function areEqual(left: unknown, right: unknown): boolean {
    return JSON.stringify(left) === JSON.stringify(right);
}

export function buildUuidToBackendIdMap(nodes: NodeModel[]): Map<string, number> {
    const map = new Map<string, number>();
    for (const node of nodes) {
        if (node.backendId != null) map.set(node.id, node.backendId);
    }
    return map;
}

function nodesByType<T extends NodeModel>(nodes: NodeModel[], type: NodeType): T[] {
    return nodes.filter((node) => node.type === type) as T[];
}

/**
 * `toPreviousComparable` reads a node of `previous` when its comparable depends on the side it is on (routes kept
 * in the connections of that side); by default both sides use `toComparable`.
 */
function diffNodesByBackendId<T extends { backendId: number | null }>(
    previous: T[],
    current: T[],
    toComparable: (node: T) => unknown,
    toPreviousComparable: (node: T) => unknown = toComparable
): NodeDiff<T> {
    const previousByBackendId = new Map<number, T>();
    for (const node of previous) {
        if (node.backendId != null) previousByBackendId.set(node.backendId, node);
    }

    const toCreate: T[] = [];
    const toUpdate: Array<{ previous: T; current: T }> = [];
    const matchedBackendIds = new Set<number>();

    for (const node of current) {
        if (node.backendId == null) {
            toCreate.push(node);
            continue;
        }
        const previousNode = previousByBackendId.get(node.backendId);
        if (!previousNode) {
            toCreate.push(node);
            continue;
        }

        matchedBackendIds.add(node.backendId);
        if (!areEqual(toPreviousComparable(previousNode), toComparable(node))) {
            toUpdate.push({ previous: previousNode, current: node });
        }
    }

    const toDelete: T[] = [];
    for (const [backendId, previousNode] of previousByBackendId) {
        if (!matchedBackendIds.has(backendId)) toDelete.push(previousNode);
    }

    return { toCreate, toUpdate, toDelete };
}

function toDecisionTableComparable(node: DecisionTableNodeModel, allNodes: NodeModel[]): unknown {
    const resolveComparableNodeRef = (uuid: string | null): number | `temp:${string}` | null => {
        if (!uuid) return null;
        const backendId = allNodes.find((candidate) => candidate.id === uuid)?.backendId ?? null;
        return backendId != null ? backendId : (`temp:${uuid}` as const);
    };

    return {
        node_name: node.node_name,
        condition_groups: node.data.table.condition_groups
            .filter((group) => group.valid !== false)
            .sort((a, b) => (a.order ?? Number.MAX_SAFE_INTEGER) - (b.order ?? Number.MAX_SAFE_INTEGER))
            .map((group, index) => ({
                group_name: group.group_name,
                group_type: group.group_type,
                expression: group.expression,
                conditions: group.conditions.map((condition) => ({
                    condition_name: condition.condition_name,
                    condition: condition.condition,
                })),
                manipulation: group.manipulation,
                next_node_id: resolveComparableNodeRef(group.next_node),
                order: typeof group.order === 'number' ? group.order : index + 1,
            })),
        default_next_node_id: resolveComparableNodeRef(node.data.table.default_next_node),
        next_error_node_id: resolveComparableNodeRef(node.data.table.next_error_node),
        metadata: toNodeMetadata(node),
    };
}

function toStartComparable(node: StartNodeModel): unknown {
    return { variables: node.data.initialState ?? {}, metadata: toNodeMetadata(node) };
}

function toPythonComparable(node: PythonNodeModel): unknown {
    return {
        node_name: node.node_name,
        // secret_ids order is incidental (which secret record happened to resolve first), not a
        // real difference — sort it so two independent reconstructions of the same set don't
        // register as a change.
        python_code: { ...node.data, secret_ids: [...(node.data.secret_ids || [])].sort() },
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        test_input: node.test_input ?? {},
        ...storageFilePicksPayload(sortedStorageFilePicks(node.graphStorageFilePermissions)),
        metadata: toNodeMetadata(node),
    };
}

function toTaskComparable(node: TaskNodeModel): unknown {
    return {
        node_name: node.node_name,
        instructions: node.data.instructions,
        output_schema: node.data.output_schema ?? {},
        remember_output: node.data.remember_output ?? false,
        agent_definition: node.data.agent_definition ?? null,
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        surface_list: node.data.surface_list ?? [],
        inline_surface: node.data.inline_surface ?? null,
        metadata: toNodeMetadata(node),
    };
}

function toAgentTaskComparableRef(ref: { id?: number; tempId?: string }): { id: number | null; tempId: string | null } {
    return ref.id != null ? { id: ref.id, tempId: null } : { id: null, tempId: ref.tempId ?? null };
}

function toAgentComparable(node: AgentNodeModel): unknown {
    return {
        node_name: node.node_name,
        agent_definition: node.data.agent_definition ?? null,
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        surface_list: node.data.surface_list ?? [],
        inline_surface: node.data.inline_surface ?? null,
        // Array order is significant — index === task order. Do NOT sort this array.
        tasks: (node.data.tasks ?? []).map((t) => ({
            id: t.id ?? null,
            ...(t.id == null ? { tempId: t.tempId } : {}),
            name: t.name,
            instructions: t.instructions,
            output_schema: t.output_schema ?? {},
            contextRefs: (t.contextRefs ?? []).map(toAgentTaskComparableRef).sort((a, b) => {
                const aKey = a.id != null ? `id:${a.id}` : `tempId:${a.tempId}`;
                const bKey = b.id != null ? `id:${b.id}` : `tempId:${b.tempId}`;
                return aKey.localeCompare(bKey);
            }),
        })),
        metadata: toNodeMetadata(node),
    };
}

function toFileExtractorComparable(node: FileExtractorNodeModel): unknown {
    return {
        node_name: node.node_name,
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        ...storageFilePicksPayload(sortedStorageFilePicks(node.graphStorageFilePermissions)),
        metadata: toNodeMetadata(node),
    };
}

function toAudioToTextComparable(node: AudioToTextNodeModel): unknown {
    return {
        node_name: node.node_name,
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        ...storageFilePicksPayload(sortedStorageFilePicks(node.graphStorageFilePermissions)),
        metadata: toNodeMetadata(node),
    };
}

function toEndComparable(node: EndNodeModel): unknown {
    return {
        output_map: node.data.output_map ?? { ...MISSING_END_OUTPUT_MAP },
        metadata: toNodeMetadata(node),
    };
}

function toSubgraphComparable(node: SubGraphNodeModel): unknown {
    return {
        node_name: node.node_name,
        subgraph: node.data.id,
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        separate_session: node.separate_session ?? false,
        metadata: toNodeMetadata(node),
    };
}

function toWebhookComparable(node: WebhookTriggerNodeModel): unknown {
    return {
        node_name: node.node_name,
        python_code: {
            ...node.data.python_code,
            secret_ids: [...(node.data.python_code.secret_ids || [])].sort(),
        },
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        webhook_trigger_path: '',
        webhook_trigger: node.data.webhook_trigger,
        test_payload: node.data.test_payload ?? {},
        ...storageFilePicksPayload(sortedStorageFilePicks(node.graphStorageFilePermissions)),
        metadata: toNodeMetadata(node),
    };
}

function toTelegramComparable(node: TelegramTriggerNodeModel): unknown {
    return {
        node_name: node.node_name,
        telegram_bot_api_key_secret_id: node.data.telegram_bot_api_key_secret_id,
        webhook_trigger: node.data.webhook_trigger,
        fields: node.data.fields,
        test_payload: node.data.test_payload ?? {},
        metadata: toNodeMetadata(node),
    };
}

function toScheduleComparable(node: ScheduleTriggerNodeModel): unknown {
    return {
        node_name: node.node_name,
        isActive: node.data.isActive,
        runMode: node.data.runMode,
        startDateTime: node.data.startDateTime,
        intervalEvery: node.data.intervalEvery,
        intervalUnit: node.data.intervalUnit,
        weekdays: node.data.weekdays,
        endType: node.data.endType,
        endDateTime: node.data.endDateTime,
        maxRuns: node.data.maxRuns,
        timezone: node.data.timezone,
        // currentRuns is excluded: it is a read-only backend counter, not user-configurable.
        // Including it would mark nodes as dirty after every server response.
        metadata: toNodeMetadata(node),
    };
}

function toNoteComparable(node: GraphNoteModel): unknown {
    return {
        node_name: node.node_name,
        content: node.data.content,
        metadata: toNoteMetadata(node),
    };
}

function toKnowledgeRetrieverComparable(node: KnowledgeRetrieverNodeModel): unknown {
    const data = node.data;
    return {
        node_name: node.node_name,
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        source_collection: data?.source_collection ?? null,
        rag_type: data?.rag_type ?? null,
        rag_id: data?.rag_id ?? null,
        query: data?.query ?? '',
        search_method: data?.search_method ?? null,
        search_configs: data?.search_configs ?? null,
        continue_on_search_error: data?.continue_on_search_error ?? false,
        metadata: toNodeMetadata(node),
    };
}

function toKeyValueComparable(node: KeyValueNodeModel): unknown {
    return {
        node_name: node.node_name,
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        key_value_table: node.data?.key_value_table ?? null,
        mode: node.data?.mode ?? DEFAULT_KEY_VALUE_MODE,
        entries: node.data?.entries ?? [],
        metadata: toNodeMetadata(node),
    };
}

/**
 * A route is compared by the backend id of its target, or `temp:<canvas id>` for a target not saved yet, both
 * read from `flow`, the side the node is on (its routes are that side's connections).
 */
function toHumanApprovalComparable(node: HumanApprovalNodeModel, flow: FlowModel): unknown {
    const resolveRef = (canvasId: string | null): number | `temp:${string}` | null => {
        if (!canvasId) return null;
        const backendId = flow.nodes.find((candidate) => candidate.id === canvasId)?.backendId ?? null;
        return backendId != null ? backendId : (`temp:${canvasId}` as const);
    };
    return {
        node_name: node.node_name,
        input_map: node.input_map || {},
        output_variable_path: node.output_variable_path || null,
        message: node.data.message,
        approver_user_ids: node.data.approver_user_ids,
        response_type: node.data.response_type,
        choices: node.data.choices,
        allow_multiple_choices: node.data.allow_multiple_choices,
        allow_other_answer: node.data.allow_other_answer,
        timeout_enabled: node.data.timeout_enabled,
        timeout_seconds: node.data.timeout_seconds,
        routes: humanApprovalRouteTargets(node, flow.connections).map(({ route, targetNodeId }) => ({
            outcome: route.outcome,
            next_node: resolveRef(targetNodeId),
        })),
        metadata: toNodeMetadata(node),
    };
}

interface CdtConditionGroupUi {
    group_name: string;
    order?: number;
    expression?: string | null;
    prompt_id?: string | null;
    manipulation?: string | null;
    continue_flag?: boolean;
    continue?: boolean;
    route_code?: string | null;
    next_node?: string | null;
    dock_visible?: boolean;
    field_expressions?: Record<string, unknown>;
    field_manipulations?: Record<string, unknown>;
    section?: string | null;
}

function toCdtComparable(node: ClassificationDecisionTableNodeModel, allNodes: NodeModel[]): unknown {
    const tableData = node.data?.table;
    const resolveRef = (uuid: string | null): number | `temp:${string}` | null => {
        if (!uuid) return null;
        const backendId = allNodes.find((n) => n.id === uuid)?.backendId ?? null;
        return backendId != null ? backendId : (`temp:${uuid}` as const);
    };

    const preCode = tableData?.pre_computation?.code || tableData?.pre_computation_code || null;
    const postCode = tableData?.post_computation?.code || tableData?.post_computation_code || null;

    return {
        node_name: node.node_name,
        pre_computation_code: preCode,
        condition_groups: ((tableData?.condition_groups || []) as CdtConditionGroupUi[])
            .sort((a, b) => (a.order ?? Number.MAX_SAFE_INTEGER) - (b.order ?? Number.MAX_SAFE_INTEGER))
            .map((g, idx) => ({
                group_name: g.group_name,
                order: typeof g.order === 'number' ? g.order : idx + 1,
                expression: g.expression || null,
                prompt_id: g.prompt_id || null,
                manipulation: g.manipulation || null,
                continue_flag: !!(g.continue_flag ?? g.continue),
                route_code: g.route_code || null,
                section: g.section ?? null,
                next_node_id: resolveRef(g.next_node ?? null),
                dock_visible: g.dock_visible !== false,
                field_expressions: g.field_expressions || {},
                field_manipulations: (g.field_manipulations || {}) as Record<string, string>,
            })),
        prompt_configs: Object.entries((tableData?.prompts || {}) as Record<string, PromptConfig>)
            .sort(([a], [b]) => a.localeCompare(b))
            .map(([key, cfg]) => ({
                prompt_key: key,
                prompt_text: cfg.prompt_text ?? '',
                llm_config: cfg.llm_config ?? null,
                output_schema: cfg.output_schema ?? null,
                result_variable: cfg.result_variable ?? '',
                variable_mappings: cfg.variable_mappings ?? {},
                kind: cfg.kind ?? 'llm',
                decision_config: cfg.decision_config ?? null,
                questions: cfg.questions ?? {},
                input_map: cfg.input_map ?? {},
            })),
        default_llm_config: tableData?.default_llm_config ?? null,
        use_default_llm_config: tableData?.use_default_llm_config ?? false,
        fallback_llm_config: tableData?.fallback_llm_config ?? null,
        default_next_node: tableData?.default_next_node || null,
        next_error_node: tableData?.next_error_node || null,
        pre_input_map: tableData?.pre_computation?.input_map || tableData?.pre_input_map || {},
        pre_output_variable_path:
            tableData?.pre_computation?.output_variable_path || tableData?.pre_output_variable_path || null,
        ...storageFilePicksPayload(
            sortedStorageFilePicks(node.preGraphStorageFilePermissions),
            'pre_graph_storage_file_permissions'
        ),
        post_computation_code: postCode,
        post_input_map: tableData?.post_computation?.input_map || tableData?.post_input_map || {},
        post_output_variable_path:
            tableData?.post_computation?.output_variable_path || tableData?.post_output_variable_path || null,
        ...storageFilePicksPayload(
            sortedStorageFilePicks(node.postGraphStorageFilePermissions),
            'post_graph_storage_file_permissions'
        ),
        pre_secret_ids: [...(tableData?.pre_computation?.secret_ids || [])].sort(),
        post_secret_ids: [...(tableData?.post_computation?.secret_ids || [])].sort(),
        pre_execution_timeout: tableData?.pre_computation?.execution_timeout,
        post_execution_timeout: tableData?.post_computation?.execution_timeout,
        sections: ((tableData?.sections || []) as CdtSection[])
            .slice()
            .sort((a, b) => a.id.localeCompare(b.id))
            .map((s) => ({
                id: s.id,
                name: s.name,
                color: normalizeCdtSectionColor(s.metadata?.color),
            })),
        // Mirrors `payload.ts`. Without it a node whose only change is a new
        // explanation never reaches `toUpdate`.
        metadata: { ...toNodeMetadata(node), explanations: toStoredCdtExplanations(node.explanations) },
    };
}

export function getNodeDiff(previous: FlowModel, current: FlowModel): NodeDiffByType {
    return {
        startNodes: diffNodesByBackendId(
            nodesByType<StartNodeModel>(previous.nodes, NodeType.START),
            nodesByType<StartNodeModel>(current.nodes, NodeType.START),
            toStartComparable
        ),
        pythonNodes: diffNodesByBackendId(
            nodesByType<PythonNodeModel>(previous.nodes, NodeType.PYTHON),
            nodesByType<PythonNodeModel>(current.nodes, NodeType.PYTHON),
            toPythonComparable
        ),
        taskNodes: diffNodesByBackendId(
            nodesByType<TaskNodeModel>(previous.nodes, NodeType.TASK),
            nodesByType<TaskNodeModel>(current.nodes, NodeType.TASK),
            toTaskComparable
        ),
        agentNodes: diffNodesByBackendId(
            nodesByType<AgentNodeModel>(previous.nodes, NodeType.AGENT),
            nodesByType<AgentNodeModel>(current.nodes, NodeType.AGENT),
            toAgentComparable
        ),
        fileExtractorNodes: diffNodesByBackendId(
            nodesByType<FileExtractorNodeModel>(previous.nodes, NodeType.FILE_EXTRACTOR),
            nodesByType<FileExtractorNodeModel>(current.nodes, NodeType.FILE_EXTRACTOR),
            toFileExtractorComparable
        ),
        audioToTextNodes: diffNodesByBackendId(
            nodesByType<AudioToTextNodeModel>(previous.nodes, NodeType.AUDIO_TO_TEXT),
            nodesByType<AudioToTextNodeModel>(current.nodes, NodeType.AUDIO_TO_TEXT),
            toAudioToTextComparable
        ),
        endNodes: diffNodesByBackendId(
            nodesByType<EndNodeModel>(previous.nodes, NodeType.END),
            nodesByType<EndNodeModel>(current.nodes, NodeType.END),
            toEndComparable
        ),
        subgraphNodes: diffNodesByBackendId(
            nodesByType<SubGraphNodeModel>(previous.nodes, NodeType.SUBGRAPH),
            nodesByType<SubGraphNodeModel>(current.nodes, NodeType.SUBGRAPH),
            toSubgraphComparable
        ),
        webhookNodes: diffNodesByBackendId(
            nodesByType<WebhookTriggerNodeModel>(previous.nodes, NodeType.WEBHOOK_TRIGGER),
            nodesByType<WebhookTriggerNodeModel>(current.nodes, NodeType.WEBHOOK_TRIGGER),
            toWebhookComparable
        ),
        telegramNodes: diffNodesByBackendId(
            nodesByType<TelegramTriggerNodeModel>(previous.nodes, NodeType.TELEGRAM_TRIGGER),
            nodesByType<TelegramTriggerNodeModel>(current.nodes, NodeType.TELEGRAM_TRIGGER),
            toTelegramComparable
        ),
        scheduleNodes: diffNodesByBackendId(
            nodesByType<ScheduleTriggerNodeModel>(previous.nodes, NodeType.SCHEDULE_TRIGGER),
            nodesByType<ScheduleTriggerNodeModel>(current.nodes, NodeType.SCHEDULE_TRIGGER),
            toScheduleComparable
        ),
        decisionTableNodes: diffNodesByBackendId(
            nodesByType<DecisionTableNodeModel>(previous.nodes, NodeType.TABLE),
            nodesByType<DecisionTableNodeModel>(current.nodes, NodeType.TABLE),
            (n) => toDecisionTableComparable(n, current.nodes)
        ),
        noteNodes: diffNodesByBackendId(
            nodesByType<GraphNoteModel>(previous.nodes, NodeType.NOTE),
            nodesByType<GraphNoteModel>(current.nodes, NodeType.NOTE),
            toNoteComparable
        ),
        classificationDecisionTableNodes: diffNodesByBackendId(
            nodesByType<ClassificationDecisionTableNodeModel>(previous.nodes, NodeType.CLASSIFICATION_TABLE),
            nodesByType<ClassificationDecisionTableNodeModel>(current.nodes, NodeType.CLASSIFICATION_TABLE),
            (n) => toCdtComparable(n, current.nodes)
        ),
        knowledgeRetrieverNodes: diffNodesByBackendId(
            nodesByType<KnowledgeRetrieverNodeModel>(previous.nodes, NodeType.KNOWLEDGE_RETRIEVER),
            nodesByType<KnowledgeRetrieverNodeModel>(current.nodes, NodeType.KNOWLEDGE_RETRIEVER),
            toKnowledgeRetrieverComparable
        ),
        keyValueNodes: diffNodesByBackendId(
            nodesByType<KeyValueNodeModel>(previous.nodes, NodeType.KEY_VALUE),
            nodesByType<KeyValueNodeModel>(current.nodes, NodeType.KEY_VALUE),
            toKeyValueComparable
        ),
        humanApprovalNodes: diffNodesByBackendId(
            nodesByType<HumanApprovalNodeModel>(previous.nodes, NodeType.HUMAN_APPROVAL),
            nodesByType<HumanApprovalNodeModel>(current.nodes, NodeType.HUMAN_APPROVAL),
            (n) => toHumanApprovalComparable(n, current),
            (n) => toHumanApprovalComparable(n, previous)
        ),
    };
}

function getPlainConnections(flow: FlowModel): ConnectionModel[] {
    const nodeById = new Map(flow.nodes.map((node) => [node.id, node]));
    return flow.connections.filter((conn) => {
        const source = nodeById.get(conn.sourceNodeId);
        const target = nodeById.get(conn.targetNodeId);
        if (!source || !target) return false;
        // These nodes store their routes on their own row, so their connections are not edges.
        return (
            source.type !== NodeType.TABLE &&
            source.type !== NodeType.CLASSIFICATION_TABLE &&
            source.type !== NodeType.HUMAN_APPROVAL
        );
    });
}

export function getConnectionDiff(previous: FlowModel, current: FlowModel, idMap: Map<string, number>): ConnectionDiff {
    const prevEdges = getPlainConnections(previous);
    const currEdges = getPlainConnections(current);
    const prevNodeIdMap = buildUuidToBackendIdMap(previous.nodes);
    const toNodeRefKey = (backendId: number | undefined, nodeUuid: string): string =>
        backendId != null ? String(backendId) : nodeUuid;

    const prevByKey = new Map<string, ConnectionModel>();
    for (const conn of prevEdges) {
        const source = prevNodeIdMap.get(conn.sourceNodeId);
        const target = prevNodeIdMap.get(conn.targetNodeId);
        if (source != null && target != null) {
            prevByKey.set(
                `${toNodeRefKey(source, conn.sourceNodeId)}__${toNodeRefKey(target, conn.targetNodeId)}`,
                conn
            );
        }
    }

    const currByKey = new Map<string, ConnectionModel>();
    for (const conn of currEdges) {
        const source = idMap.get(conn.sourceNodeId);
        const target = idMap.get(conn.targetNodeId);
        currByKey.set(`${toNodeRefKey(source, conn.sourceNodeId)}__${toNodeRefKey(target, conn.targetNodeId)}`, conn);
    }

    const toDelete: ConnectionModel[] = [];
    for (const [key, conn] of prevByKey) {
        if (!currByKey.has(key)) toDelete.push(conn);
    }

    const toCreate: ConnectionModel[] = [];
    for (const [key, conn] of currByKey) {
        if (!prevByKey.has(key)) toCreate.push(conn);
    }

    const toUpdate: ConnectionModel[] = [];
    for (const [key, currConn] of currByKey) {
        const prevConn = prevByKey.get(key);
        if (!prevConn || currConn.data?.id == null) continue;
        // The backend row still holds bends the canvas does not use (they were dropped on load because
        // the node they belonged to was stored at an outdated size). They are cleared now, or they would
        // come back on the next open once that node's row no longer marks them as outdated.
        if (hasStoredWaypoints(prevConn) && !hasPersistedWaypoints(currConn)) {
            toUpdate.push(currConn);
            continue;
        }
        if (!hasPersistedWaypoints(currConn) && !hasPersistedWaypoints(prevConn)) continue;
        if (waypointsChanged(prevConn.waypoints, currConn.waypoints)) {
            toUpdate.push(currConn);
        }
    }

    return { toCreate, toDelete, toUpdate };
}
