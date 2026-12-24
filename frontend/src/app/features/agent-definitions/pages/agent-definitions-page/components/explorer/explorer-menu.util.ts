import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { CREATE_TOOL_TOUR_ANCHORS } from '../../../../../create-tool-tour/create-tool-tour-anchors';
import { ToolCardMenuAction } from '../../../../../tools/models/tool-card.model';
import { Surface } from '../../../../models/surface.model';
import { BranchTreeNode } from '../../../../models/tree-node.model';
import { ExplorerMenuItem } from './explorer-context-menu/explorer-menu.model';

/** "Labels…" in a section's ⋮: the label picker. */
export const LABELS_MENU_ACTION = 'labels';

/** "Labels…" in a section's ⋮: the label picker for the multi-selected items (or the one open). */
export function sectionLabelsMenuItem(resource: ResourceCode, selectedCount: number): ExplorerMenuItem {
    return {
        id: LABELS_MENU_ACTION,
        label: selectedCount > 0 ? `Labels… (${selectedCount})` : 'Labels…',
        resource,
        action: ActionCode.Update,
        disabled: selectedCount === 0,
    };
}

/** The Tools section header's "+" menu. */
export const TOOLS_SECTION_MENU_ACTION = {
    newPythonTool: 'new-python-tool',
    newMcpTool: 'new-mcp-tool',
    selectAll: 'tool-select-all',
    import: 'tool-import',
    export: 'tool-export',
    deleteUnused: 'tool-delete-unused',
} as const;

/** The Tools section header's ⋮. Built-in tools are not exportable. */
export function toolsSectionMenuItems(selectedCount: number, hasExportableTools: boolean): ExplorerMenuItem[] {
    return [
        {
            id: TOOLS_SECTION_MENU_ACTION.import,
            label: 'Import',
            resource: ResourceCode.Tools,
            action: ActionCode.Create,
        },
        {
            id: TOOLS_SECTION_MENU_ACTION.export,
            label: 'Export…',
            resource: ResourceCode.Tools,
            action: ActionCode.Export,
            disabled: !hasExportableTools,
        },
        {
            id: TOOLS_SECTION_MENU_ACTION.selectAll,
            label: 'Select all',
            resource: ResourceCode.Tools,
            action: ActionCode.Read,
        },
        sectionLabelsMenuItem(ResourceCode.Tools, selectedCount),
        deleteSelectedMenuItem(ResourceCode.Tools, selectedCount),
        {
            id: TOOLS_SECTION_MENU_ACTION.deleteUnused,
            label: 'Delete all unused',
            resource: ResourceCode.Tools,
            action: ActionCode.Delete,
            danger: true,
        },
    ];
}

export function toolsSectionAddMenuItems(): ExplorerMenuItem[] {
    return [
        {
            id: TOOLS_SECTION_MENU_ACTION.newPythonTool,
            label: 'Python',
            resource: ResourceCode.Tools,
            action: ActionCode.Create,
            tourAnchor: CREATE_TOOL_TOUR_ANCHORS.addPythonTool,
        },
        {
            id: TOOLS_SECTION_MENU_ACTION.newMcpTool,
            label: 'MCP',
            resource: ResourceCode.Tools,
            action: ActionCode.Create,
        },
    ];
}

export const AGENTS_SECTION_MENU_ACTION = {
    import: 'import-agents',
    export: 'export-agents',
} as const;

/** "Delete selected" in a section's ⋮: the rows picked with Ctrl/Cmd + click or Shift + click. */
export const DELETE_SELECTED_ACTION = 'delete-selected';

export function deleteSelectedMenuItem(resource: ResourceCode, selectedCount: number): ExplorerMenuItem {
    return {
        id: DELETE_SELECTED_ACTION,
        label: selectedCount > 0 ? `Delete selected (${selectedCount})` : 'Delete selected',
        resource,
        action: ActionCode.Delete,
        disabled: selectedCount === 0,
        danger: true,
    };
}

/** A tool's ⋮, on its row and on its open page. `copyBlockedReason`: why this user cannot copy it, if they cannot. */
export function toolMenuItems(builtIn: boolean, copyBlockedReason: string | null): ExplorerMenuItem[] {
    const items: (ExplorerMenuItem & { id: ToolCardMenuAction })[] = [
        {
            id: 'duplicate',
            label: builtIn ? 'Create editable copy' : 'Duplicate',
            resource: ResourceCode.Tools,
            action: ActionCode.Create,
            disabledReason: copyBlockedReason ?? undefined,
        },
        // Read-only: anyone who sees the tool may see who authored it.
        { id: 'view_details', label: 'View details', resource: ResourceCode.Tools, action: ActionCode.Read },
        { id: 'show_used_places', label: 'Show used places', resource: ResourceCode.Tools, action: ActionCode.Read },
        { id: 'export', label: 'Export', resource: ResourceCode.Tools, action: ActionCode.Export },
        { id: 'delete', label: 'Delete', resource: ResourceCode.Tools, action: ActionCode.Delete, danger: true },
    ];
    // A built-in tool has no author and cannot be deleted.
    return builtIn ? items.filter((item) => item.id !== 'view_details' && item.id !== 'delete') : items;
}

export function agentsSectionMenuItems(selectedCount: number): ExplorerMenuItem[] {
    return [
        {
            id: AGENTS_SECTION_MENU_ACTION.import,
            label: 'Import',
            resource: ResourceCode.Agents,
            action: ActionCode.Create,
        },
        {
            id: AGENTS_SECTION_MENU_ACTION.export,
            label: 'Export…',
            resource: ResourceCode.Agents,
            action: ActionCode.Export,
        },
        sectionLabelsMenuItem(ResourceCode.Agents, selectedCount),
        deleteSelectedMenuItem(ResourceCode.Agents, selectedCount),
    ];
}

/**
 * Copying an agent copies the surfaces it owns too, so the server then also requires Surfaces:Create
 * and refuses the whole copy without it.
 */
export function canDuplicateAgent(
    agentId: number,
    surfaces: readonly Surface[],
    permissions: Pick<PermissionsService, 'can'>
): boolean {
    if (!permissions.can(ResourceCode.Agents, ActionCode.Create)) return false;
    const ownsSurface = surfaces.some((surface) => surface.owner_agent === agentId);
    return !ownsSurface || permissions.can(ResourceCode.Surfaces, ActionCode.Create);
}

/** Whether the user may pick this item of the node's menu; Duplicate on an agent also needs `canDuplicateAgent`. */
export function isTreeNodeMenuItemAllowed(
    node: BranchTreeNode,
    item: ExplorerMenuItem,
    surfaces: readonly Surface[],
    permissions: Pick<PermissionsService, 'can'>
): boolean {
    if (node.kind === 'agent' && item.id === 'duplicate') return canDuplicateAgent(node.agentId, surfaces, permissions);
    return permissions.can(item.resource, item.action);
}

export function treeNodeMenuItems(node: BranchTreeNode): ExplorerMenuItem[] {
    switch (node.kind) {
        case 'agent':
            return [
                { id: 'duplicate', label: 'Duplicate', resource: ResourceCode.Agents, action: ActionCode.Create },
                // Authorship is read-only, so seeing the agent is enough to see who created and edited it.
                { id: 'view-details', label: 'View details', resource: ResourceCode.Agents, action: ActionCode.Read },
                { id: 'export', label: 'Export', resource: ResourceCode.Agents, action: ActionCode.Export },
                {
                    id: 'delete',
                    label: 'Delete',
                    resource: ResourceCode.Agents,
                    action: ActionCode.Delete,
                    danger: true,
                },
            ];
        case 'surface':
            if (node.ownerAgentId == null || node.locked) {
                return [
                    { id: 'duplicate', label: 'Duplicate', resource: ResourceCode.Surfaces, action: ActionCode.Create },
                    {
                        id: 'view-details',
                        label: 'View details',
                        resource: ResourceCode.Surfaces,
                        action: ActionCode.Read,
                    },
                    {
                        id: 'delete',
                        label: 'Delete',
                        resource: ResourceCode.Surfaces,
                        action: ActionCode.Delete,
                        danger: true,
                    },
                ];
            }
            return [
                {
                    id: 'open-source',
                    resource: ResourceCode.Surfaces,
                    action: ActionCode.Read,
                    label: 'Open in Shared Surfaces',
                },
                // Detaching surface requires Update permission for Agents, not the Surfaces
                { id: 'detach', resource: ResourceCode.Agents, action: ActionCode.Update, label: 'Detach from agent' },
            ];
        default:
            return [];
    }
}

export function menuPositionFromClick(event: MouseEvent, menuWidth = 170): { x: number; y: number } {
    const target = event.currentTarget as HTMLElement;
    const rect = target.getBoundingClientRect();
    return {
        x: Math.min(rect.left, window.innerWidth - menuWidth - 8),
        y: rect.bottom + 4,
    };
}
