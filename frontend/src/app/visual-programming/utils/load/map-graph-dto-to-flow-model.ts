import { GraphContentDto, GraphDto } from '../../../features/flows/models/graph.model';
import { isNumberedNodeType } from '../../core/helpers/node-number.util';
import { normalizeTableNodeSize } from '../../core/helpers/node-size.util';
import { ConnectionModel } from '../../core/models/connection.model';
import { FlowModel } from '../../core/models/flow.model';
import { NodeModel } from '../../core/models/node.model';
import { mapClassificationDecisionTableToConnections } from './connections/classification-decision-table-connections.mapper';
import { mapDecisionTableToConnections } from './connections/decision-table-connections.mapper';
import { mapHumanApprovalToConnections } from './connections/human-approval-connections.mapper';
import { mapEdgesToConnections } from './connections/plain-edge.mapper';
import { hasOutdatedStoredSize } from './node-dto-metadata-to-flow-metadata.mapper';
import { mapAgentNodeToModel } from './nodes/agent-node.mapper';
import { mapAudioToTextNodeToModel } from './nodes/audio-to-text-node.mapper';
import { mapClassificationDecisionTableNodeToModel } from './nodes/classification-decision-table-node.mapper';
import { mapDecisionTableNodeToModel } from './nodes/decision-table-node.mapper';
import { mapEndNodeToModel } from './nodes/end-node.mapper';
import { mapFileExtractorNodeToModel } from './nodes/file-extractor-node.mapper';
import { mapGraphNoteToModel } from './nodes/graph-note.mapper';
import { mapHumanApprovalNodeToModel } from './nodes/human-approval-node.mapper';
import { mapKeyValueNodeToModel } from './nodes/key-value-node.mapper';
import { mapKnowledgeRetrieverNodeToModel } from './nodes/knowledge-retriever-node.mapper';
import { mapPythonNodeToModel } from './nodes/python-node.mapper';
import { mapScheduleTriggerNodeToModel } from './nodes/schedule-trigger-node.mapper';
import { mapStartNodeToModel } from './nodes/start-node.mapper';
import { mapSubGraphNodeToModel } from './nodes/subgraph-node.mapper';
import { mapTaskNodeToModel } from './nodes/task-node.mapper';
import { mapTelegramTriggerNodeToModel } from './nodes/telegram-trigger-node.mapper';
import { mapWebhookTriggerNodeToModel } from './nodes/webhook-trigger-node.mapper';
import { resolveClassificationDecisionTableNodeRefs } from './ref-resolvers/classification-decision-table-refs';
import { resolveDecisionTableNodeRefs } from './ref-resolvers/decision-table-refs';

/**
 * Gives a numbered node whose number is missing or already taken the next free one. The backend
 * keeps numbers unique per graph, so this only fires on data it should never send; it is logged.
 * Start, End and Note nodes are never numbered.
 */
function deduplicateNodeNumbers(nodes: NodeModel[], graphId: number): NodeModel[] {
    const seen = new Set<number>();
    const reassigned: string[] = [];
    let next = Math.max(0, ...nodes.map((node) => node.nodeNumber ?? 0)) + 1;
    const result = nodes.map((node) => {
        if (!isNumberedNodeType(node.type)) return node;
        if (node.nodeNumber == null || seen.has(node.nodeNumber)) {
            const nodeNumber = next++;
            seen.add(nodeNumber);
            reassigned.push(`backendId=${node.backendId} ${node.nodeNumber ?? 'none'}->${nodeNumber}`);
            return { ...node, nodeNumber };
        }
        seen.add(node.nodeNumber);
        return node;
    });
    if (reassigned.length > 0) {
        console.warn(
            `[load][node-number] graphId=${graphId} reassigned missing/duplicate numbers: ${reassigned.join(', ')}`
        );
    }
    return result;
}

/**
 * Every node row of the graph. Only rows saved before node sizes came from frontend constants carry
 * a stored size, so a node list added after that change never needs to be listed here.
 */
function storedNodeRows(graph: GraphContentDto): { id: number; metadata?: unknown }[] {
    return [
        ...(graph.start_node_list ?? []),
        ...(graph.python_node_list ?? []),
        ...(graph.task_node_list ?? []),
        ...(graph.agent_node_list ?? []),
        ...(graph.file_extractor_node_list ?? []),
        ...(graph.audio_transcription_node_list ?? []),
        ...(graph.subgraph_node_list ?? []),
        ...(graph.graph_note_list ?? []),
        ...(graph.webhook_trigger_node_list ?? []),
        ...(graph.telegram_trigger_node_list ?? []),
        ...(graph.schedule_trigger_node_list ?? []),
        ...(graph.end_node_list ?? []),
        ...(graph.decision_table_node_list ?? []),
        ...(graph.classification_decision_table_node_list ?? []),
        ...(graph.knowledge_node_list ?? []),
        ...(graph.key_value_node_list ?? []),
    ];
}

/** Backend ids of the nodes stored with a size they are no longer drawn at (see `hasOutdatedStoredSize`). */
function findNodesWithOutdatedStoredSize(graph: GraphContentDto, nodeByBackendId: Map<number, NodeModel>): Set<number> {
    const outdated = new Set<number>();
    for (const row of storedNodeRows(graph)) {
        const node = nodeByBackendId.get(row.id);
        // A table's drawn height follows its rows, as normalizeFlowPorts sets it later in the load.
        if (node && hasOutdatedStoredSize(row.metadata, node.type, normalizeTableNodeSize(node).size)) {
            outdated.add(row.id);
        }
    }
    return outdated;
}

/** A partial import's content has no Flow files: an imported flow starts with none. */
export function mapGraphDtoToFlowModel(
    graph: GraphContentDto & Pick<GraphDto, 'id'> & Partial<Pick<GraphDto, 'storage_file_permissions'>>
): FlowModel {
    // ── 1. Map each backend node list to UI node models ──────────────────
    const startNodes = (graph.start_node_list ?? []).map((n) => mapStartNodeToModel(n));
    const pythonNodes = (graph.python_node_list ?? []).map((n) => mapPythonNodeToModel(n));
    const taskNodes = (graph.task_node_list ?? []).map((n) => mapTaskNodeToModel(n));
    const agentNodes = (graph.agent_node_list ?? []).map((n) => mapAgentNodeToModel(n));
    const fileExtractorNodes = (graph.file_extractor_node_list ?? []).map((n) => mapFileExtractorNodeToModel(n));
    const audioToTextNodes = (graph.audio_transcription_node_list ?? []).map((n) => mapAudioToTextNodeToModel(n));
    const subGraphNodes = (graph.subgraph_node_list ?? []).map((n) => mapSubGraphNodeToModel(n));
    const noteNodes = (graph.graph_note_list ?? []).map((n) => mapGraphNoteToModel(n));
    const webhookTriggerNodes = (graph.webhook_trigger_node_list ?? []).map((n) => mapWebhookTriggerNodeToModel(n));
    const telegramTriggerNodes = (graph.telegram_trigger_node_list ?? []).map((n) => mapTelegramTriggerNodeToModel(n));
    const scheduleTriggerNodes = (graph.schedule_trigger_node_list ?? []).map((n) => mapScheduleTriggerNodeToModel(n));
    const endNodes = (graph.end_node_list ?? []).map((n) => mapEndNodeToModel(n));
    const decisionTableNodes = (graph.decision_table_node_list ?? []).map((n) => mapDecisionTableNodeToModel(n));
    const classificationDecisionTableNodes = (graph.classification_decision_table_node_list ?? []).map((n) =>
        mapClassificationDecisionTableNodeToModel(n)
    );
    const knowledgeRetrieverNodes = (graph.knowledge_node_list ?? []).map((n) => mapKnowledgeRetrieverNodeToModel(n));
    const keyValueNodes = (graph.key_value_node_list ?? []).map((n) => mapKeyValueNodeToModel(n));
    const humanApprovalNodes = (graph.human_approval_node_list ?? []).map((n) => mapHumanApprovalNodeToModel(n));

    // ── 2. Combine into one flat node list ───────────────────────────────
    const allNodes: NodeModel[] = [
        ...startNodes,
        ...pythonNodes,
        ...taskNodes,
        ...agentNodes,
        ...fileExtractorNodes,
        ...audioToTextNodes,
        ...subGraphNodes,
        ...noteNodes,
        ...webhookTriggerNodes,
        ...telegramTriggerNodes,
        ...scheduleTriggerNodes,
        ...endNodes,
        ...decisionTableNodes,
        ...classificationDecisionTableNodes,
        ...knowledgeRetrieverNodes,
        ...keyValueNodes,
        ...humanApprovalNodes,
    ];

    // ── 3. Build backendId ↔ UUID lookup maps ────────────────────────────
    const backendIdToUuid = new Map<number, string>();
    const nodeByBackendId = new Map<number, NodeModel>();
    for (const n of allNodes) {
        if (n.backendId != null) {
            if (backendIdToUuid.has(n.backendId)) {
                const existing = nodeByBackendId.get(n.backendId);
                console.warn(
                    `[load] backendId collision: ${n.backendId} — "${n.node_name}" (${n.type}) ` +
                        `vs "${existing?.node_name}" (${existing?.type})`
                );
            }
            backendIdToUuid.set(n.backendId, n.id);
            nodeByBackendId.set(n.backendId, n);
        }
    }

    // ── 4. Patch DT node data: replace backend integer refs with UUIDs ───
    resolveDecisionTableNodeRefs(decisionTableNodes, graph.decision_table_node_list ?? [], backendIdToUuid);

    // ── 4b. Resolve CDT refs (default/error nodes + condition group next_node) ──
    resolveClassificationDecisionTableNodeRefs(
        classificationDecisionTableNodes,
        graph.classification_decision_table_node_list ?? [],
        backendIdToUuid
    );

    // ── 4c. Build nodeByUuid map for CDT connections ─────────────────────
    const nodeByUuid = new Map<string, NodeModel>();
    for (const n of allNodes) {
        nodeByUuid.set(n.id, n);
    }

    // ── 5. Map all edge lists to canvas connections ──────────────────────
    const allConnections: ConnectionModel[] = [
        ...mapEdgesToConnections(
            graph.edge_list ?? [],
            backendIdToUuid,
            nodeByBackendId,
            findNodesWithOutdatedStoredSize(graph, nodeByBackendId)
        ),
        ...mapDecisionTableToConnections(
            decisionTableNodes,
            backendIdToUuid,
            nodeByBackendId,
            graph.decision_table_node_list ?? []
        ),
        ...mapClassificationDecisionTableToConnections(classificationDecisionTableNodes, nodeByUuid),
        ...mapHumanApprovalToConnections(humanApprovalNodes, graph.human_approval_node_list ?? [], nodeByBackendId),
    ];

    const duplicateConnectionIds = allConnections
        .map((c) => c.id)
        .filter((id, index, arr) => arr.indexOf(id) !== index);
    if (duplicateConnectionIds.length > 0) {
        console.warn(
            `[load][duplicate-connection-ids] graphId=${graph.id} duplicateIds=${JSON.stringify(duplicateConnectionIds)}`
        );
    }

    return {
        nodes: deduplicateNodeNumbers(allNodes, graph.id),
        connections: allConnections,
        storageFilePermissions: graph.storage_file_permissions ?? [],
    };
}
