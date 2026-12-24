import { ConnectionModel } from '../models/connection.model';
import { HumanApprovalNodeModel } from '../models/node.model';
import {
    HUMAN_APPROVAL_ROUTES,
    HumanApprovalRoute,
    humanApprovalRoutesFor,
} from '../rules/human-approval-ports/human-approval-ports';

export interface HumanApprovalRouteTarget {
    route: HumanApprovalRoute;
    /** Canvas id of the node the route leads to; null when the outcome's port is not connected. */
    targetNodeId: string | null;
}

/**
 * Where each outcome of `node` leads, read from the connections leaving its outcome ports: the canvas
 * keeps a Human approval node's routes only there. Every route is listed, in port order; one the node does
 * not have (another form's, or Timeout while the timeout is off) leads nowhere.
 */
export function humanApprovalRouteTargets(
    node: HumanApprovalNodeModel,
    connections: readonly ConnectionModel[]
): HumanApprovalRouteTarget[] {
    const nodeRoutes = humanApprovalRoutesFor(node.data);
    return HUMAN_APPROVAL_ROUTES.map((route) => {
        if (!nodeRoutes.includes(route)) return { route, targetNodeId: null };
        const sourcePortId = `${node.id}_${route.role}`;
        const connection = connections.find(
            (candidate) => candidate.sourceNodeId === node.id && candidate.sourcePortId === sourcePortId
        );
        return { route, targetNodeId: connection?.targetNodeId ?? null };
    });
}
