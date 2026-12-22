import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity, selectionDenialReason } from '@shared/utils';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { CREATE_TOOL_TOUR_ANCHORS } from '../../../../../create-tool-tour/create-tool-tour-anchors';
import { ToolCardMenuAction } from '../../../../../tools/models/tool-card.model';
import { AgentDefinition } from '../../../../models/agent-definition.model';
import { Surface } from '../../../../models/surface.model';
import { BranchTreeNode } from '../../../../models/tree-node.model';
import { ExplorerMenuItem, ExplorerMenuSubject } from './explorer-context-menu/explorer-menu.model';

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

/**
 * Whether the user may pick this item of the menu opened on `node`. An action on an agent is judged on that agent's
 * own actions; detaching a surface edits its owner agent. Creating (Duplicate, which also needs `canDuplicateAgent`)
 * is a type-level question.
 */
export function isTreeNodeMenuItemAllowed(
    node: ExplorerMenuSubject,
    item: ExplorerMenuItem,
    surfaces: readonly Surface[],
    permissions: Pick<PermissionsService, 'can'>,
    agents: readonly Pick<AgentDefinition, 'id' | 'entity_actions_allowed'>[]
): boolean {
    if (node.kind === 'agent' && item.id === 'duplicate') return canDuplicateAgent(node.agentId, surfaces, permissions);
    const agentId = agentActedOn(node, item);
    if (agentId === undefined) return permissions.can(item.resource, item.action);
    const agent = agents.find((candidate) => candidate.id === agentId) ?? {};
    return canOnEntity(agent, item.action, permissions, item.resource);
}

/** The agent a menu item acts on: the agent row's own, or a surface's owner when detaching it; none for a create. */
function agentActedOn(node: ExplorerMenuSubject, item: ExplorerMenuItem): number | undefined {
    if (item.action === ActionCode.Create) return undefined;
    if (node.kind === 'agent') return node.agentId;
    if (node.kind === 'surface' && item.id === 'detach') return node.ownerAgentId;
    return undefined;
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

/** What a section's selection item does to each selected item, as its refusal reason words it. */
const SELECTION_ACTION_VERBS: Partial<Record<string, string>> = {
    [LABELS_MENU_ACTION]: 'change the labels of',
    [DELETE_SELECTED_ACTION]: 'delete',
};

/**
 * A section's "Labels…" and "Delete selected" act on every selected item (labels are part of the item, so changing
 * them needs its Edit): each is disabled, with the reason, when some of those items do not allow its action.
 */
export function gateSelectionMenuItems(
    items: ExplorerMenuItem[],
    selected: readonly { readonly entity_actions_allowed?: readonly ActionCode[] }[],
    permissions: Pick<PermissionsService, 'can'>
): ExplorerMenuItem[] {
    return items.map((item) => {
        const verb = SELECTION_ACTION_VERBS[item.id];
        if (verb === undefined || item.disabled) return item;
        const reason = selectionDenialReason(
            selected,
            (entity) => canOnEntity(entity, item.action, permissions, item.resource),
            verb
        );
        return reason === null ? item : { ...item, disabledReason: reason };
    });
}
