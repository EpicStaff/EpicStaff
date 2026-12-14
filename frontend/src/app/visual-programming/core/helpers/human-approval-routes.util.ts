import { ConnectionModel } from '../models/connection.model';
import { HumanApprovalNodeModel } from '../models/node.model';
import { HUMAN_APPROVAL_ROUTES, HumanApprovalRoute } from '../rules/human-approval-ports/human-approval-ports';

export interface HumanApprovalRouteTarget {
    route: HumanApprovalRoute;
    /** Canvas id of the node the route leads to; null when the outcome's port is not connected. */
    targetNodeId: string | null;
}

/**
 * Where each outcome of `node` leads, read from the connections leaving its outcome ports: the canvas
 * keeps a Human approval node's routes only there. Every route is listed, in port order; one whose port
 * the node does not draw (Timeout while the timeout is off) has no connection, so it leads nowhere.
 */
export function humanApprovalRouteTargets(
    node: HumanApprovalNodeModel,
    connections: readonly ConnectionModel[]
): HumanApprovalRouteTarget[] {
    return HUMAN_APPROVAL_ROUTES.map((route) => {
        const sourcePortId = `${node.id}_${route.role}`;
        const connection = connections.find(
            (candidate) => candidate.sourceNodeId === node.id && candidate.sourcePortId === sourcePortId
        );
        return { route, targetNodeId: connection?.targetNodeId ?? null };
    });
}
