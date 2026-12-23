import { IPoint } from '@foblex/2d';
import { NodeType } from '@shared/models';

import { ConnectionModel } from '../../../core/models/connection.model';
import { Edge } from '../../../core/models/edge.model';
import { NodeModel } from '../../../core/models/node.model';
import { CustomPortId } from '../../../core/models/port.model';
import { createFlowConnection } from '../../connection.factory';
import { getInputPortRole, getOutputPortRole } from '../../node-port-roles';
import { clampPosition, isFiniteNumber } from '../metadata-bounds';

function extractPersistedWaypoints(metadata: Record<string, unknown>): IPoint[] | undefined {
    const raw = metadata?.['waypoints'];
    if (!Array.isArray(raw) || raw.length === 0) return undefined;
    const waypoints: IPoint[] = [];
    for (const entry of raw as unknown[]) {
        if (typeof entry !== 'object' || entry === null) return undefined;
        const { x, y } = entry as { x?: unknown; y?: unknown };
        if (!isFiniteNumber(x) || !isFiniteNumber(y)) return undefined;
        waypoints.push({ x: clampPosition(x), y: clampPosition(y) });
    }
    return waypoints;
}

/**
 * Maps plain edges (edge_list) to canvas connections.
 * Skips edges where the source is a TABLE or HUMAN_APPROVAL node — those are
 * handled by their own connection mappers.
 *
 * @param nodesWithOutdatedStoredSize backend ids of nodes stored with a size they are no longer
 *                                    drawn at (see `hasOutdatedStoredSize`)
 */
export function mapEdgesToConnections(
    edges: Edge[],
    backendIdToUuid: Map<number, string>,
    nodeByBackendId: Map<number, NodeModel>,
    nodesWithOutdatedStoredSize: ReadonlySet<number>
): ConnectionModel[] {
    const connections: ConnectionModel[] = [];

    for (const edge of edges) {
        const sourceUuid = backendIdToUuid.get(edge.start_node_id);
        const targetUuid = backendIdToUuid.get(edge.end_node_id);
        if (!sourceUuid || !targetUuid) {
            console.warn('[load:edges] skip edge: missing node uuid mapping', {
                edgeId: edge.id,
                startNodeId: edge.start_node_id,
                endNodeId: edge.end_node_id,
                hasSourceUuid: !!sourceUuid,
                hasTargetUuid: !!targetUuid,
            });
            continue;
        }

        const sourceNode = nodeByBackendId.get(edge.start_node_id);
        const targetNode = nodeByBackendId.get(edge.end_node_id);
        if (!sourceNode || !targetNode) {
            console.warn('[load:edges] skip edge: missing node model by backend id', {
                edgeId: edge.id,
                startNodeId: edge.start_node_id,
                endNodeId: edge.end_node_id,
                hasSourceNode: !!sourceNode,
                hasTargetNode: !!targetNode,
            });
            continue;
        }

        // These nodes store their routes on their own row; their mappers draw them.
        if (sourceNode.type === NodeType.TABLE || sourceNode.type === NodeType.HUMAN_APPROVAL) {
            continue;
        }

        // Old rows were saved at a different node size, so the bends placed on a wire of such a node
        // no longer meet its ports: the wire is routed afresh instead of restoring them.
        const touchesOutdatedNode =
            nodesWithOutdatedStoredSize.has(edge.start_node_id) || nodesWithOutdatedStoredSize.has(edge.end_node_id);
        const restoredWaypoints = touchesOutdatedNode ? undefined : extractPersistedWaypoints(edge.metadata ?? {});

        connections.push({
            ...createFlowConnection(
                sourceUuid,
                targetUuid,
                `${sourceUuid}_${getOutputPortRole(sourceNode.type)}` as CustomPortId,
                `${targetUuid}_${getInputPortRole(targetNode.type)}` as CustomPortId
            ),
            data: edge,
            ...(restoredWaypoints ? { waypoints: restoredWaypoints, userAdjustedWaypoints: true } : {}),
        });
    }

    return connections;
}
