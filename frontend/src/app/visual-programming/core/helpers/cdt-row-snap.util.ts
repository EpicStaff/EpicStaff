import { IPoint } from '@foblex/2d';
import { NodeType } from '@shared/models';

import { ConnectionModel } from '../models/connection.model';
import { ConditionGroup } from '../models/decision-table.model';
import { ClassificationDecisionTableNodeModel, DecisionTableNodeModel, NodeModel } from '../models/node.model';
import { slugifyPortName } from './helpers';
import {
    CDT_HEADER_HEIGHT,
    CDT_ROW_HEIGHT,
    DT_HEADER_HEIGHT,
    DT_ROW_HEIGHT,
    HUMAN_APPROVAL_HEADER_HEIGHT,
    HUMAN_APPROVAL_ROW_HEIGHT,
} from './node-size.util';

/** Vertical distance (px) within which a dropped node's input port magnetically snaps to a
 *  connected Decision Table (plain or Classification) row's output port. */
const ROW_SNAP_THRESHOLD_PX = 30;

/** Either row-based table node type — the plain Decision Table and the Classification
 *  Decision Table share this file's row-geometry formulas (see module comment below). */
export type RowBasedTableNodeModel = DecisionTableNodeModel | ClassificationDecisionTableNodeModel;

/**
 * Shared row-geometry helpers for BOTH decision-table node types (`TABLE`, `CLASSIFICATION_TABLE`),
 * keyed off `tableNode.type`. Exactly ONE definition per formula — see individual functions below.
 */

/**
 * Same row-visibility/order rule as the two node components' `conditionGroups` getters:
 * the CDT additionally requires `dock_visible` and `route_code` (mirroring its template's
 * `@if (group.route_code)` guard); the plain DT has no such guard. Both sort by `order`.
 */
export function getVisibleRouteGroups(tableNode: RowBasedTableNodeModel): ConditionGroup[] {
    const allGroups = (tableNode.data?.table?.condition_groups ?? []) as ConditionGroup[];
    const visible =
        tableNode.type === NodeType.CLASSIFICATION_TABLE
            ? allGroups.filter((group) => group.valid !== false && !!group.dock_visible && !!group.route_code)
            : allGroups.filter((group) => group.valid !== false);
    return visible.sort((a, b) => (a.order ?? Number.MAX_SAFE_INTEGER) - (b.order ?? Number.MAX_SAFE_INTEGER));
}

/**
 * Resolves the 0-based rendered row index for an output port role (route/group rows, then
 * Default, then Error). The CDT matches by `route_code`; the plain DT has none and matches by
 * `group_name` instead — fixing stale rows after a reorder that doesn't change the port count.
 * Accepts either the raw role or its normalized id-suffix form (see slugifyPortName).
 */
export function resolveRowIndex(tableNode: RowBasedTableNodeModel, portRole: string): number | null {
    const routeGroups = getVisibleRouteGroups(tableNode);

    const defaultOffset = Math.max(routeGroups.length, 1);
    if (portRole === 'decision-default') return defaultOffset;
    if (portRole === 'decision-error') return defaultOffset + 1;

    if (tableNode.type === NodeType.CLASSIFICATION_TABLE) {
        const match = /^decision-route-(.+)$/.exec(portRole);
        if (!match) return null;
        const routeKey = slugifyPortName(match[1]);
        const index = routeGroups.findIndex(
            (group) => slugifyPortName(group.route_code || group.group_name) === routeKey
        );
        return index >= 0 ? index : null;
    }

    const match = /^decision-out-(.+)$/.exec(portRole);
    if (!match) return null;
    const groupNameKey = slugifyPortName(match[1]);
    const index = routeGroups.findIndex((group) => slugifyPortName(group.group_name) === groupNameKey);
    return index >= 0 ? index : null;
}

/**
 * The one copy of the row-port-centre formula, taking the table's top y explicitly so callers
 * that only know the node's future top (e.g. a spec checking an arranged position)
 * can compute an offset without a real node model — just its type.
 */
export function getRowPortCenterYFromTop(
    topY: number,
    rowIndex: number,
    nodeType: NodeType.TABLE | NodeType.CLASSIFICATION_TABLE
): number {
    const [headerHeight, rowHeight] =
        nodeType === NodeType.TABLE ? [DT_HEADER_HEIGHT, DT_ROW_HEIGHT] : [CDT_HEADER_HEIGHT, CDT_ROW_HEIGHT];
    return topY + headerHeight + rowHeight * rowIndex + rowHeight / 2;
}

/**
 * Exported so `getPortPosition` (core/geometry/port-position.ts) computes an output port's
 * true y-position with this same formula, rather than duplicating it.
 */
export function getRowPortCenterY(tableNode: RowBasedTableNodeModel, rowIndex: number): number {
    return getRowPortCenterYFromTop(tableNode.position.y, rowIndex, tableNode.type);
}

/**
 * Snap targets for `draggedNode`'s top edge: one per incoming connection from a Decision Table
 * (plain or Classification) or Human approval row — the top that centres the node's input port on that row — plus,
 * when there are two or more, their mean (so a node fed by e.g. Default + Error can sit between
 * them; the row pitch puts that midpoint off the 20px grid, so drag alone can't reach it).
 * Returns the candidate nearest `proposedPosition.y` within `ROW_SNAP_THRESHOLD_PX`, else null.
 * Only the y axis is touched — x is the caller's concern.
 */
export function computeRowSnapY(
    draggedNode: NodeModel,
    proposedPosition: IPoint,
    allNodes: NodeModel[],
    connections: ConnectionModel[]
): number | null {
    const candidates: number[] = [];
    for (const connection of connections) {
        if (connection.targetNodeId !== draggedNode.id) continue;
        const tableNode = allNodes.find((n) => n.id === connection.sourceNodeId);
        if (tableNode?.type === NodeType.HUMAN_APPROVAL) {
            const outputPorts = (tableNode.ports ?? []).filter((port) => port.port_type === 'output');
            const rowIndex = outputPorts.findIndex((port) => port.id === connection.sourcePortId);
            if (rowIndex < 0) continue;
            const rowCenterY =
                tableNode.position.y +
                HUMAN_APPROVAL_HEADER_HEIGHT +
                HUMAN_APPROVAL_ROW_HEIGHT * rowIndex +
                HUMAN_APPROVAL_ROW_HEIGHT / 2;
            candidates.push(rowCenterY - draggedNode.size.height / 2);
            continue;
        }
        if (!tableNode || (tableNode.type !== NodeType.CLASSIFICATION_TABLE && tableNode.type !== NodeType.TABLE)) {
            continue;
        }
        const portRole = tableNode.ports?.find((p) => p.id === connection.sourcePortId)?.role;
        const rowIndex = portRole ? resolveRowIndex(tableNode, portRole) : null;
        if (rowIndex === null) continue;
        candidates.push(getRowPortCenterY(tableNode, rowIndex) - draggedNode.size.height / 2);
    }
    if (candidates.length >= 2) {
        candidates.push(candidates.reduce((sum, y) => sum + y, 0) / candidates.length);
    }

    let nearest: number | null = null;
    for (const candidate of candidates) {
        const distance = Math.abs(proposedPosition.y - candidate);
        if (distance > ROW_SNAP_THRESHOLD_PX) continue;
        if (nearest === null || distance < Math.abs(proposedPosition.y - nearest)) nearest = candidate;
    }
    return nearest;
}
