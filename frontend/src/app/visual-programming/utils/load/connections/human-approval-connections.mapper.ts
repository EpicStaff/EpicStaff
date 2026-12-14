import { ConnectionModel } from '../../../core/models/connection.model';
import { GetHumanApprovalNodeRequest } from '../../../core/models/human-approval-node.model';
import { HumanApprovalNodeModel, NodeModel } from '../../../core/models/node.model';
import { CustomPortId } from '../../../core/models/port.model';
import { humanApprovalRoutesFor } from '../../../core/rules/human-approval-ports/human-approval-ports';
import { createFlowConnection } from '../../connection.factory';
import { getInputPortRole } from '../../node-port-roles';

/**
 * Draws one connection per route a Human approval node stores (`approved_next_node_id`, ...), from the
 * outcome's port to the target's input. The routes live only in these connections on the canvas.
 * `humanApprovalNodes[i]` is the model of `backendNodes[i]`.
 */
export function mapHumanApprovalToConnections(
    humanApprovalNodes: HumanApprovalNodeModel[],
    backendNodes: GetHumanApprovalNodeRequest[],
    nodeByBackendId: Map<number, NodeModel>
): ConnectionModel[] {
    const connections: ConnectionModel[] = [];

    humanApprovalNodes.forEach((node, index) => {
        const dto = backendNodes[index];
        if (!dto) return;

        for (const route of humanApprovalRoutesFor(node.data.timeout_enabled)) {
            const targetBackendId = dto[route.nextNodeIdField];
            if (targetBackendId == null) continue;
            const target = nodeByBackendId.get(targetBackendId);
            if (!target) {
                console.warn(`[human-approval-connections] ${route.nextNodeIdField}=${targetBackendId} not found`);
                continue;
            }
            connections.push(
                createFlowConnection(
                    node.id,
                    target.id,
                    `${node.id}_${route.role}` as CustomPortId,
                    `${target.id}_${getInputPortRole(target.type)}` as CustomPortId
                )
            );
        }
    });

    return connections;
}
