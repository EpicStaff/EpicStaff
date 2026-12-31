import { IPoint } from '@foblex/2d';
import { NodeType } from '@shared/models';

import { withSortedStorageFilePicks } from '../../core/helpers/node-storage-access.util';
import { ConnectionModel } from '../../core/models/connection.model';
import { FlowModel } from '../../core/models/flow.model';
import { canonicalStorageFilePermissions } from '../../core/models/flow-files.model';
import { NodeModel } from '../../core/models/node.model';

export function hasPersistedWaypoints(conn: ConnectionModel): boolean {
    return conn.userAdjustedWaypoints === true && (conn.waypoints?.length ?? 0) > 0;
}

/** Whether the edge row this connection was loaded from holds bends (whether or not the canvas uses them). */
export function hasStoredWaypoints(conn: ConnectionModel): boolean {
    const stored = conn.data?.metadata?.['waypoints'];
    return Array.isArray(stored) && stored.length > 0;
}

/** The bends an edge save writes: the hand-placed ones, or none for a wire the router draws. */
export function waypointsToPersist(conn: ConnectionModel): IPoint[] {
    return hasPersistedWaypoints(conn) ? conn.waypoints! : [];
}

/**
 * Strips what is never saved, so it must not count as unsaved changes: `waypoints` of non-user-adjusted
 * connections (router-computed, mirroring `hasPersistedWaypoints`) and the server's `has_active_approvers`.
 * The Flow files are kept: they are saved with the flow. They and a node's picks are compared in one fixed order: the
 * server stores none, so the same rows or picks in another order are no unsaved change.
 */
export function toDirtyComparableFlowState(flow: FlowModel): FlowModel {
    return {
        nodes: flow.nodes.map((node) => withoutActiveApprovers(withSortedStorageFilePicks(node))),
        storageFilePermissions: canonicalStorageFilePermissions(flow.storageFilePermissions),
        connections: flow.connections.map((conn) => {
            if (conn.userAdjustedWaypoints === true) return conn;
            const rest: ConnectionModel = { ...conn };
            delete rest.waypoints;
            return rest;
        }),
    };
}

function withoutActiveApprovers(node: NodeModel): NodeModel {
    if (node.type !== NodeType.HUMAN_APPROVAL) return node;
    return { ...node, data: { ...node.data, has_active_approvers: undefined } };
}

export function waypointsChanged(prev: IPoint[] | undefined, curr: IPoint[] | undefined): boolean {
    if ((prev?.length ?? 0) !== (curr?.length ?? 0)) return true;
    return JSON.stringify(prev ?? []) !== JSON.stringify(curr ?? []);
}

export function mergeWaypointsIntoMetadata(
    existingMetadata: Record<string, unknown>,
    waypoints: IPoint[]
): Record<string, unknown> {
    return { ...existingMetadata, waypoints };
}
