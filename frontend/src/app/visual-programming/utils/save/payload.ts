import { CustomPythonCode } from '@shared/models';

import { DEFAULT_KEY_VALUE_MODE, MISSING_END_OUTPUT_MAP } from '../../core/constants/default-node-data';
import { visibleSecretIds } from '../../core/helpers/code-secret-ids.util';
import { slugifyPortName } from '../../core/helpers/helpers';
import { humanApprovalRouteTargets } from '../../core/helpers/human-approval-routes.util';
import { isNumberedNodeType } from '../../core/helpers/node-number.util';
import { storageFilePicksPayload, withPicksOfFlowFileRows } from '../../core/helpers/node-storage-access.util';
import { AgentNodeTaskUi, AgentNodeTaskWrite } from '../../core/models/agent-node.model';
import { CdtSection, normalizeCdtSectionColor } from '../../core/models/cdt-section.model';
import {
    CreateClassificationDecisionTableNodeRequest,
    CreatePromptConfigRequest,
} from '../../core/models/classification-decision-table-node.model';
import { ConnectionModel } from '../../core/models/connection.model';
import {
    CreateConditionGroupRequest,
    CreateDecisionTableNodeRequest,
} from '../../core/models/decision-table-node.model';
import { FlowModel } from '../../core/models/flow.model';
import { canonicalStorageFilePermissions, FlowFilePermission } from '../../core/models/flow-files.model';
import {
    ClassificationDecisionTableNodeModel,
    DecisionTableNodeModel,
    HumanApprovalNodeModel,
    NodeModel,
    NodePythonCode,
    ScheduleTriggerNodeModel,
} from '../../core/models/node.model';
import { toStoredCdtExplanations } from '../cdt-explanations';
import { isPythonCodeBlockSaved } from './cdt-python-code-block';
import { hasPersistedWaypoints, mergeWaypointsIntoMetadata, waypointsToPersist } from './edge-waypoints.helpers';
import { toNodeMetadata, toNoteMetadata } from './metadata';
import { ConnectionDiff, CreatedNodeItemKeys, NodeDiff, NodeDiffByType } from './types';

/**
 * The code as saved: hidden secrets (`null`) are left out, since the backend keeps every hidden link whatever the list
 * says and refuses a `null` where the code has none.
 */
function withVisibleSecretIds(pythonCode: NodePythonCode): CustomPythonCode {
    const { secret_ids: secretIds, ...rest } = pythonCode;
    return secretIds ? { ...rest, secret_ids: visibleSecretIds(secretIds) } : rest;
}

function resolveNodeRef(
    uuid: string | null,
    allNodes: NodeModel[],
    idMap: Map<string, number>
): { backendId: number | null; tempId: string | null } {
    if (!uuid) return { backendId: null, tempId: null };
    const fromMap = idMap.get(uuid);
    if (fromMap != null) return { backendId: fromMap, tempId: null };
    const fromNode = allNodes.find((node) => node.id === uuid)?.backendId ?? null;
    return fromNode != null ? { backendId: fromNode, tempId: null } : { backendId: null, tempId: uuid };
}

function buildDecisionTableNodePayload(
    node: DecisionTableNodeModel,
    graphId: number,
    allNodes: NodeModel[],
    idMap: Map<string, number>
): Record<string, unknown> {
    const tableData = node.data.table;
    const conditionGroups: Array<CreateConditionGroupRequest & Record<string, unknown>> = tableData.condition_groups
        .filter((group) => group.valid !== false)
        .sort((a, b) => (a.order ?? Number.MAX_SAFE_INTEGER) - (b.order ?? Number.MAX_SAFE_INTEGER))
        .map((group, index) => {
            const resolved = resolveNodeRef(group.next_node, allNodes, idMap);
            return {
                group_name: group.group_name,
                group_type: group.group_type,
                expression: group.expression,
                conditions: group.conditions.map((condition) => ({
                    condition_name: condition.condition_name,
                    condition: condition.condition,
                })),
                manipulation: group.manipulation,
                next_node_id: resolved.backendId,
                ...(resolved.tempId ? { next_node_temp_id: resolved.tempId } : {}),
                order: typeof group.order === 'number' ? group.order : index + 1,
            };
        });

    const defaultNext = resolveNodeRef(tableData.default_next_node, allNodes, idMap);
    const nextError = resolveNodeRef(tableData.next_error_node, allNodes, idMap);

    return {
        graph: graphId,
        node_name: node.node_name,
        condition_groups: conditionGroups,
        default_next_node_id: defaultNext.backendId,
        ...(defaultNext.tempId ? { default_next_node_temp_id: defaultNext.tempId } : {}),
        next_error_node_id: nextError.backendId,
        ...(nextError.tempId ? { next_error_node_temp_id: nextError.tempId } : {}),
        metadata: toNodeMetadata(node),
    } satisfies CreateDecisionTableNodeRequest & Record<string, unknown>;
}

/**
 * Each route goes as `<outcome>_next_node_id`, plus `<outcome>_next_node_temp_id` for a target created in the same
 * save; the routes are read from the node's connections, which are never sent as edges.
 */
function buildHumanApprovalNodePayload(
    node: HumanApprovalNodeModel,
    graphId: number,
    current: FlowModel,
    idMap: Map<string, number>
): Record<string, unknown> {
    const routes: Record<string, unknown> = {};
    for (const { route, targetNodeId } of humanApprovalRouteTargets(node, current.connections)) {
        const resolved = resolveNodeRef(targetNodeId, current.nodes, idMap);
        routes[route.nextNodeIdField] = resolved.backendId;
        if (resolved.tempId) routes[route.nextNodeTempIdField] = resolved.tempId;
    }

    return {
        graph: graphId,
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
        ...routes,
        metadata: toNodeMetadata(node),
    };
}

function buildScheduleBlock(node: ScheduleTriggerNodeModel): Record<string, unknown> {
    const d = node.data;

    if (d.runMode === 'once') {
        return {
            run_mode: 'once',
            start_date_time: d.startDateTime,
            interval: null,
            end: { type: 'never', date_time: null, max_runs: null },
            timezone: d.timezone,
        };
    }

    const unitAllowsWeekdays = d.intervalUnit === 'days' || d.intervalUnit === 'weeks';
    const interval = {
        every: d.intervalEvery,
        unit: d.intervalUnit,
        weekdays: unitAllowsWeekdays ? d.weekdays : [],
    };

    let end: Record<string, unknown>;
    if (d.endType === 'on_date') {
        end = { type: 'on_date', date_time: d.endDateTime, max_runs: null };
    } else if (d.endType === 'after_n_runs') {
        end = { type: 'after_n_runs', date_time: null, max_runs: d.maxRuns };
    } else {
        end = { type: 'never', date_time: null, max_runs: null };
    }

    return { run_mode: 'repeat', start_date_time: d.startDateTime, interval, end, timezone: d.timezone };
}

function serializeCDTFieldExpressions(fieldExpressions: Record<string, unknown>): Record<string, string> {
    const result: Record<string, string> = {};
    for (const [key, value] of Object.entries(fieldExpressions)) {
        if (typeof value === 'object' && value !== null && 'operator' in value) {
            const expr = value as { field?: string; operator?: string; value?: unknown };
            const field = expr.field || key;
            const op = expr.operator || '==';
            const val = expr.value;
            result[field] = typeof val === 'string' ? `${op} "${val}"` : `${op} ${val}`;
        } else {
            result[key] = String(value);
        }
    }
    return result;
}

function buildCdtNodePayload(
    node: ClassificationDecisionTableNodeModel,
    graphId: number,
    allNodes: NodeModel[],
    idMap: Map<string, number>,
    connections: ConnectionModel[]
): Record<string, unknown> {
    const tableData = node.data.table;
    const preComp = tableData.pre_computation;
    const postComp = tableData.post_computation;
    const preCodeValue = preComp?.code || tableData.pre_computation_code || '';
    const postCodeValue = postComp?.code || tableData.post_computation_code || '';

    const conditionGroups = (tableData.condition_groups ?? [])
        .sort((a, b) => (a.order ?? Number.MAX_SAFE_INTEGER) - (b.order ?? Number.MAX_SAFE_INTEGER))
        .map((g, idx) => {
            // Resolve next_node only when route_code is present.
            let targetUuid: string | null = null;
            if (g.route_code) {
                targetUuid = g.next_node ?? null;
                if (!targetUuid) {
                    const routePortId = `${node.id}_decision-route-${slugifyPortName(g.route_code)}`;
                    const conn = connections.find((c) => c.sourceNodeId === node.id && c.sourcePortId === routePortId);
                    if (conn) targetUuid = conn.targetNodeId;
                }
            }

            const resolved = resolveNodeRef(targetUuid, allNodes, idMap);

            return {
                group_name: g.group_name,
                order: typeof g.order === 'number' ? g.order : idx + 1,
                expression: g.expression || null,
                // Link the group to its prompt by prompt_key (g.prompt_id holds the
                // key). The backend resolves it node-locally, so a prompt created in
                // this same save connects in one payload. `prompt` (numeric id) is
                // still sent for back-compat; the backend prefers prompt_key.
                prompt_key: g.prompt_id ?? null,
                prompt: tableData.prompts?.[g.prompt_id ?? '']?.backendId ?? null,
                manipulation: g.manipulation || null,
                continue_flag: !!(g.continue_flag ?? g.continue),
                route_code: g.route_code || null,
                section: g.section ?? null,
                next_node_id: resolved.backendId,
                ...(resolved.tempId ? { next_node_temp_id: resolved.tempId } : {}),
                dock_visible: g.dock_visible !== false,
                field_expressions: serializeCDTFieldExpressions(g.field_expressions ?? {}),
                field_manipulations: g.field_manipulations ?? {},
            };
        });

    let defaultTargetUuid: string | null = tableData.default_next_node ?? null;
    if (!defaultTargetUuid) {
        const conn = connections.find(
            (c) => c.sourceNodeId === node.id && c.sourcePortId === `${node.id}_decision-default`
        );
        if (conn) defaultTargetUuid = conn.targetNodeId;
    }

    let errorTargetUuid: string | null = tableData.next_error_node ?? null;
    if (!errorTargetUuid) {
        const conn = connections.find(
            (c) => c.sourceNodeId === node.id && c.sourcePortId === `${node.id}_decision-error`
        );
        if (conn) errorTargetUuid = conn.targetNodeId;
    }

    const defaultRef = resolveNodeRef(defaultTargetUuid, allNodes, idMap);
    const errorRef = resolveNodeRef(errorTargetUuid, allNodes, idMap);

    const preSecretIds = preComp?.secret_ids || [];
    const postSecretIds = postComp?.secret_ids || [];

    return {
        graph: graphId,
        node_name: node.node_name,
        pre_python_code: isPythonCodeBlockSaved(preCodeValue, preSecretIds)
            ? {
                  code: preCodeValue,
                  entrypoint: preComp?.entrypoint ?? 'main',
                  global_kwargs: preComp?.global_kwargs ?? {},
                  secret_ids: visibleSecretIds(preSecretIds),
                  execution_timeout: preComp?.execution_timeout,
              }
            : null,
        pre_input_map: preComp?.input_map ?? tableData.pre_input_map ?? {},
        pre_output_variable_path: preComp?.output_variable_path || tableData.pre_output_variable_path || null,
        ...storageFilePicksPayload(node.preGraphStorageFilePermissions, 'pre_graph_storage_file_permissions'),
        post_python_code: isPythonCodeBlockSaved(postCodeValue, postSecretIds)
            ? {
                  code: postCodeValue,
                  entrypoint: postComp?.entrypoint ?? 'main',
                  global_kwargs: postComp?.global_kwargs ?? {},
                  secret_ids: visibleSecretIds(postSecretIds),
                  execution_timeout: postComp?.execution_timeout,
              }
            : null,
        post_input_map: postComp?.input_map ?? tableData.post_input_map ?? {},
        post_output_variable_path: postComp?.output_variable_path || tableData.post_output_variable_path || null,
        ...storageFilePicksPayload(node.postGraphStorageFilePermissions, 'post_graph_storage_file_permissions'),
        prompt_configs: Object.entries(tableData.prompts ?? {}).map(
            ([key, cfg]) =>
                ({
                    prompt_key: key,
                    prompt_text: cfg.prompt_text ?? '',
                    llm_config: cfg.llm_config ?? null,
                    output_schema: cfg.output_schema ?? {},
                    result_variable: cfg.result_variable ?? '',
                    variable_mappings: cfg.variable_mappings ?? {},
                    kind: cfg.kind ?? 'llm',
                    decision_config: cfg.decision_config ?? null,
                    questions: cfg.questions ?? {},
                    input_map: cfg.input_map ?? {},
                }) satisfies CreatePromptConfigRequest
        ),
        default_llm_config: tableData.default_llm_config ?? null,
        use_default_llm_config: tableData.use_default_llm_config ?? false,
        fallback_llm_config: tableData.fallback_llm_config ?? null,
        ...(defaultRef.backendId != null ? { default_next_node_id: defaultRef.backendId } : {}),
        ...(defaultRef.tempId != null ? { default_next_node_temp_id: defaultRef.tempId } : {}),
        ...(errorRef.backendId != null ? { next_error_node_id: errorRef.backendId } : {}),
        ...(errorRef.tempId != null ? { next_error_node_temp_id: errorRef.tempId } : {}),
        condition_groups: conditionGroups,
        sections: ((tableData.sections ?? []) as CdtSection[]).map((s) => ({
            id: s.id,
            name: s.name,
            metadata: { color: normalizeCdtSectionColor(s.metadata?.color) },
        })),
        // Built in the same order as `toCdtComparable`, so what the diff compared is
        // what the server receives.
        metadata: { ...toNodeMetadata(node), explanations: toStoredCdtExplanations(node.explanations) },
    } satisfies CreateClassificationDecisionTableNodeRequest & Record<string, unknown>;
}

function buildAgentTasksPayload(tasks: AgentNodeTaskUi[]): AgentNodeTaskWrite[] {
    const idByTempId = new Map<string, number>();
    for (const sibling of tasks ?? []) {
        if (sibling.tempId && sibling.id != null) idByTempId.set(sibling.tempId, sibling.id);
    }

    return (tasks ?? []).map((t, index) => {
        const contextTaskIds: number[] = [];
        const contextTaskTempIds: string[] = [];

        for (const r of t.contextRefs ?? []) {
            if (r.id != null) {
                contextTaskIds.push(r.id);
            } else if (r.tempId != null) {
                const resolvedId = idByTempId.get(r.tempId);
                if (resolvedId != null) {
                    contextTaskIds.push(resolvedId);
                } else {
                    contextTaskTempIds.push(r.tempId);
                }
            }
        }

        return {
            ...(t.id != null ? { id: t.id } : { temp_id: t.tempId }),
            name: t.name,
            order: index,
            instructions: t.instructions,
            output_schema: t.output_schema ?? {},
            context_task_ids: contextTaskIds,
            context_task_temp_ids: contextTaskTempIds,
        } satisfies AgentNodeTaskWrite;
    });
}

// The node uuid is sent on create only: the backend keeps it immutable and rejects a changed one on update.
function createdNodeItemKeys(node: NodeModel): CreatedNodeItemKeys {
    const hint = isNumberedNodeType(node.type) ? node.nodeNumber : undefined;
    return {
        id: null,
        temp_id: node.id,
        ...(node.nodeUuid != null ? { uuid: node.nodeUuid } : {}),
        ...(hint != null ? { node_number_hint: hint } : {}),
    };
}

/** The rows as the save sends them: the file and its actions; `reference_names` is read only. */
function toStorageFilePermissionsWrite(rows: FlowFilePermission[]): FlowFilePermission[] {
    return rows.map(({ storage_file, actions }) => ({ storage_file, actions }));
}

/** The rows compared whatever their order and the order of their actions: the server keeps neither. */
export function storageFilePermissionsKey(rows: readonly FlowFilePermission[]): string {
    return JSON.stringify(canonicalStorageFilePermissions(rows));
}

/**
 * The flow's Flow files when they differ from the saved flow's: then the whole list, a row of a file the reader can't
 * see (`storage_file: null`) as it is; nothing when they don't (the server keeps its rows).
 */
function changedStorageFilePermissionsPayload(
    current: FlowModel,
    savedFlow: FlowModel
): { storage_file_permissions?: FlowFilePermission[] } {
    const rows = current.storageFilePermissions;
    if (storageFilePermissionsKey(rows) === storageFilePermissionsKey(savedFlow.storageFilePermissions)) return {};
    return { storage_file_permissions: toStorageFilePermissionsWrite(rows) };
}

/**
 * @param savedFlow the flow as the backend holds it: the Flow files are sent only when `current`'s differ from it.
 */
export function buildBulkSavePayload(
    graphId: number,
    nodeDiff: NodeDiffByType,
    connectionDiff: ConnectionDiff,
    current: FlowModel,
    idMap: Map<string, number>,
    saveVersion: number,
    savedFlow: FlowModel
): Record<string, unknown> {
    // A node is sent with only the picks of rows of the flow being saved (`withPicksOfFlowFileRows`).
    const nodeItems = <T extends NodeModel>(diff: NodeDiff<T>, mapPayload: (node: T) => Record<string, unknown>) => {
        const payloadOf = (node: T) => mapPayload(withPicksOfFlowFileRows(node, current.storageFilePermissions));
        return [
            ...diff.toCreate.map((node) => ({ ...createdNodeItemKeys(node), ...payloadOf(node) })),
            ...diff.toUpdate.map(({ current: node }) => ({ id: node.backendId, ...payloadOf(node) })),
        ];
    };

    const edgeList = connectionDiff.toCreate.map((conn: ConnectionModel) => {
        const startNodeId = idMap.get(conn.sourceNodeId);
        const endNodeId = idMap.get(conn.targetNodeId);
        return {
            graph: graphId,
            ...(startNodeId != null ? { start_node_id: startNodeId } : { start_temp_id: conn.sourceNodeId }),
            ...(endNodeId != null ? { end_node_id: endNodeId } : { end_temp_id: conn.targetNodeId }),
            ...(hasPersistedWaypoints(conn)
                ? { metadata: mergeWaypointsIntoMetadata(conn.data?.metadata ?? {}, conn.waypoints!) }
                : {}),
        };
    });

    const edgeUpdateList = connectionDiff.toUpdate.map((conn: ConnectionModel) => {
        const startNodeId = idMap.get(conn.sourceNodeId);
        const endNodeId = idMap.get(conn.targetNodeId);
        return {
            id: conn.data!.id,
            graph: graphId,
            ...(startNodeId != null ? { start_node_id: startNodeId } : { start_temp_id: conn.sourceNodeId }),
            ...(endNodeId != null ? { end_node_id: endNodeId } : { end_temp_id: conn.targetNodeId }),
            // A wire the router draws carries its routed bends on the canvas; they are not the user's.
            metadata: mergeWaypointsIntoMetadata(conn.data?.metadata ?? {}, waypointsToPersist(conn)),
        };
    });

    const deleted = {
        start_node_ids: nodeDiff.startNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        python_node_ids: nodeDiff.pythonNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        task_node_ids: nodeDiff.taskNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        agent_node_ids: nodeDiff.agentNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        file_extractor_node_ids: nodeDiff.fileExtractorNodes.toDelete
            .map((n) => n.backendId!)
            .filter((id) => id != null),
        audio_transcription_node_ids: nodeDiff.audioToTextNodes.toDelete
            .map((n) => n.backendId!)
            .filter((id) => id != null),
        end_node_ids: nodeDiff.endNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        subgraph_node_ids: nodeDiff.subgraphNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        webhook_trigger_node_ids: nodeDiff.webhookNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        telegram_trigger_node_ids: nodeDiff.telegramNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        schedule_trigger_node_ids: nodeDiff.scheduleNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        decision_table_node_ids: nodeDiff.decisionTableNodes.toDelete
            .map((n) => n.backendId!)
            .filter((id) => id != null),
        graph_note_ids: nodeDiff.noteNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        classification_decision_table_node_ids: nodeDiff.classificationDecisionTableNodes.toDelete
            .map((n) => n.backendId!)
            .filter((id) => id != null),
        knowledge_node_ids: nodeDiff.knowledgeRetrieverNodes.toDelete
            .map((n) => n.backendId!)
            .filter((id) => id != null),
        key_value_node_ids: nodeDiff.keyValueNodes.toDelete.map((n) => n.backendId!).filter((id) => id != null),
        human_approval_node_ids: nodeDiff.humanApprovalNodes.toDelete
            .map((n) => n.backendId!)
            .filter((id) => id != null),
        edge_ids: connectionDiff.toDelete.map((c) => c.data?.id).filter((id): id is number => id != null),
    };

    return {
        save_version: saveVersion,
        ...changedStorageFilePermissionsPayload(current, savedFlow),
        start_node_list: nodeItems(nodeDiff.startNodes, (n) => ({
            graph: graphId,
            variables: n.data.initialState ?? {},
            metadata: toNodeMetadata(n),
        })),
        python_node_list: nodeItems(nodeDiff.pythonNodes, (n) => {
            return {
                node_name: n.node_name,
                graph: graphId,
                python_code: withVisibleSecretIds(n.data),
                input_map: n.input_map || {},
                output_variable_path: n.output_variable_path || null,
                test_input: n.test_input ?? {},
                ...storageFilePicksPayload(n.graphStorageFilePermissions),
                metadata: toNodeMetadata(n),
            };
        }),
        task_node_list: nodeItems(nodeDiff.taskNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            instructions: n.data.instructions,
            output_schema: n.data.output_schema ?? {},
            remember_output: n.data.remember_output ?? false,
            agent_definition: n.data.agent_definition ?? null,
            input_map: n.input_map || {},
            output_variable_path: n.output_variable_path || null,
            surface_list: n.data.surface_list ?? [],
            inline_surface: n.data.inline_surface ?? null,
            metadata: toNodeMetadata(n),
        })),
        agent_node_list: nodeItems(nodeDiff.agentNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            agent_definition: n.data.agent_definition ?? null,
            input_map: n.input_map || {},
            output_variable_path: n.output_variable_path || null,
            surface_list: n.data.surface_list ?? [],
            inline_surface: n.data.inline_surface ?? null,
            tasks: buildAgentTasksPayload(n.data.tasks ?? []),
            metadata: toNodeMetadata(n),
        })),
        file_extractor_node_list: nodeItems(nodeDiff.fileExtractorNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            input_map: n.input_map || {},
            output_variable_path: n.output_variable_path || null,
            ...storageFilePicksPayload(n.graphStorageFilePermissions),
            metadata: toNodeMetadata(n),
        })),
        audio_transcription_node_list: nodeItems(nodeDiff.audioToTextNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            input_map: n.input_map || {},
            output_variable_path: n.output_variable_path || null,
            ...storageFilePicksPayload(n.graphStorageFilePermissions),
            metadata: toNodeMetadata(n),
        })),
        end_node_list: nodeItems(nodeDiff.endNodes, (n) => ({
            graph: graphId,
            output_map: n.data.output_map ?? { ...MISSING_END_OUTPUT_MAP },
            metadata: toNodeMetadata(n),
        })),
        subgraph_node_list: nodeItems(nodeDiff.subgraphNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            subgraph: n.data.id,
            input_map: n.input_map || {},
            output_variable_path: n.output_variable_path || null,
            separate_session: n.separate_session ?? false,
            metadata: toNodeMetadata(n),
        })),
        webhook_trigger_node_list: nodeItems(nodeDiff.webhookNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            python_code: withVisibleSecretIds(n.data.python_code),
            input_map: n.input_map || {},
            output_variable_path: n.output_variable_path || null,
            webhook_trigger_path: '',
            webhook_trigger: n.data.webhook_trigger,
            test_payload: n.data.test_payload ?? {},
            ...storageFilePicksPayload(n.graphStorageFilePermissions),
            metadata: toNodeMetadata(n),
        })),
        telegram_trigger_node_list: nodeItems(nodeDiff.telegramNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            telegram_bot_api_key_secret_id: n.data.telegram_bot_api_key_secret_id,
            webhook_trigger: n.data.webhook_trigger,
            fields: n.data.fields,
            test_payload: n.data.test_payload ?? {},
            metadata: toNodeMetadata(n),
        })),
        schedule_trigger_node_list: nodeItems(nodeDiff.scheduleNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            is_active: n.data.startDateTime ? n.data.isActive : false,
            metadata: toNodeMetadata(n),
            schedule: n.data.startDateTime ? buildScheduleBlock(n) : null,
        })),
        decision_table_node_list: nodeItems(nodeDiff.decisionTableNodes, (n) =>
            buildDecisionTableNodePayload(n, graphId, current.nodes, idMap)
        ),
        graph_note_list: nodeItems(nodeDiff.noteNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            content: n.data.content,
            metadata: toNoteMetadata(n),
        })),
        classification_decision_table_node_list: nodeItems(nodeDiff.classificationDecisionTableNodes, (n) =>
            buildCdtNodePayload(n, graphId, current.nodes, idMap, current.connections)
        ),
        knowledge_node_list: nodeItems(nodeDiff.knowledgeRetrieverNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            input_map: n.input_map || {},
            output_variable_path: n.output_variable_path || null,
            source_collection: n.data?.source_collection ?? null,
            rag_type: n.data?.rag_type ?? null,
            rag_id: n.data?.rag_id ?? null,
            query: n.data?.query ?? '',
            search_method: n.data?.search_method ?? null,
            search_configs: n.data?.search_configs ?? null,
            continue_on_search_error: n.data?.continue_on_search_error ?? false,
            metadata: toNodeMetadata(n),
        })),
        key_value_node_list: nodeItems(nodeDiff.keyValueNodes, (n) => ({
            node_name: n.node_name,
            graph: graphId,
            input_map: n.input_map || {},
            output_variable_path: null,
            key_value_table: n.data?.key_value_table ?? null,
            mode: n.data?.mode ?? DEFAULT_KEY_VALUE_MODE,
            entries: n.data?.entries ?? [],
            metadata: toNodeMetadata(n),
        })),
        human_approval_node_list: nodeItems(nodeDiff.humanApprovalNodes, (n) =>
            buildHumanApprovalNodePayload(n, graphId, current, idMap)
        ),
        edge_list: [...edgeList, ...edgeUpdateList],
        deleted,
    };
}
