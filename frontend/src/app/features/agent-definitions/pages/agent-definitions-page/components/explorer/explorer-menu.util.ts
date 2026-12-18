import { ActionCode, LabelDto, ResourceCode } from '@shared/models';
import { canOnEntity } from '@shared/utils';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { AgentDefinition } from '../../../../models/agent-definition.model';
import { Surface } from '../../../../models/surface.model';
import { BranchTreeNode } from '../../../../models/tree-node.model';
import { ExplorerMenuItem, ExplorerMenuSubject } from './explorer-context-menu/explorer-menu.model';

/** Menu action ids for groups. Ids carrying a value are `<prefix><value>`. */
export const GROUP_MENU_ACTION = {
    moveToGroupPrefix: 'move-to-group:',
    /** Value of `moveToGroupPrefix` meaning "no group". */
    ungrouped: 'ungrouped',
    newGroup: 'new-group',
    newAgentInGroup: 'new-agent-in-group',
    renameGroup: 'rename-group',
    deleteGroup: 'delete-group',
    collapseAll: 'collapse-all',
    expandAll: 'expand-all',
} as const;

export const AGENTS_SECTION_MENU_ACTION = {
    import: 'import-agents',
    export: 'export-agents',
} as const;

/**
 * The group items of a menu (shown before the row's own items): "Move to group" and "Create group…" on
 * an agent or a shared surface, the group actions on a group header, and the Agents section menu.
 * Groups are managed under the Agents permission, like their `agent-labels/` endpoint.
 */
export function groupMenuItems(subject: ExplorerMenuSubject, groups: LabelDto[]): ExplorerMenuItem[] {
    switch (subject.kind) {
        case 'agent':
            return itemGroupMenuItems(subject.groupId ?? null, groups, ResourceCode.Agents);
        case 'surface':
            // Owned surfaces, and shared ones shown under an agent, follow the agent: not groupable here.
            return subject.ownerAgentId == null
                ? itemGroupMenuItems(subject.groupId ?? null, groups, ResourceCode.Surfaces)
                : [];
        case 'group-header': {
            const group = groups.find((candidate) => candidate.id === subject.groupId);
            if (!group) return [];
            const items: ExplorerMenuItem[] = [];
            if (subject.section === 'agents') {
                items.push({
                    id: GROUP_MENU_ACTION.newAgentInGroup,
                    label: `Create agent in ${group.name}`,
                    resource: ResourceCode.Agents,
                    action: ActionCode.Create,
                });
            }
            items.push(
                {
                    id: GROUP_MENU_ACTION.renameGroup,
                    label: 'Rename',
                    resource: ResourceCode.Agents,
                    action: ActionCode.Update,
                },
                {
                    id: GROUP_MENU_ACTION.deleteGroup,
                    label: 'Ungroup',
                    resource: ResourceCode.Agents,
                    action: ActionCode.Delete,
                    danger: true,
                }
            );
            return items;
        }
        case 'section-header': {
            const items: ExplorerMenuItem[] = [
                {
                    id: GROUP_MENU_ACTION.newGroup,
                    label: 'Create group',
                    resource: ResourceCode.Agents,
                    action: ActionCode.Create,
                },
            ];
            if (groups.length > 0) {
                items.push(
                    {
                        id: GROUP_MENU_ACTION.collapseAll,
                        label: 'Collapse all',
                        resource: ResourceCode.Agents,
                        action: ActionCode.Read,
                    },
                    {
                        id: GROUP_MENU_ACTION.expandAll,
                        label: 'Expand all',
                        resource: ResourceCode.Agents,
                        action: ActionCode.Read,
                    }
                );
            }
            return items;
        }
        default:
            return [];
    }
}

/** "Move to group" (every other group, then No group when grouped) and "Create group…". */
function itemGroupMenuItems(
    currentGroupId: number | null,
    groups: LabelDto[],
    resource: ResourceCode
): ExplorerMenuItem[] {
    const targets: ExplorerMenuItem[] = groups
        .filter((group) => group.id !== currentGroupId)
        .map((group) => ({
            id: GROUP_MENU_ACTION.moveToGroupPrefix + group.id,
            label: group.name,
            resource,
            action: ActionCode.Update,
        }));
    if (currentGroupId !== null) {
        targets.push({
            id: GROUP_MENU_ACTION.moveToGroupPrefix + GROUP_MENU_ACTION.ungrouped,
            label: 'No group',
            resource,
            action: ActionCode.Update,
        });
    }
    const items: ExplorerMenuItem[] = [];
    if (targets.length > 0) {
        items.push({
            id: 'move-to-group',
            label: 'Move to group',
            resource,
            action: ActionCode.Update,
            children: targets,
        });
    }
    // Creating a group needs Agents:Create; moving the item into it needs `resource`:Update, checked by its PATCH.
    items.push({
        id: GROUP_MENU_ACTION.newGroup,
        label: 'Create group…',
        resource: ResourceCode.Agents,
        action: ActionCode.Create,
    });
    return items;
}

export function agentsSectionMenuItems(): ExplorerMenuItem[] {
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
 * Whether the user may pick this item of the menu opened on `node`. An action on an agent (moving it to a group
 * included) is judged on that agent's own actions; detaching a surface edits its owner agent. Creating (Duplicate,
 * which also needs `canDuplicateAgent`, and "Create group…") is a type-level question.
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
                { id: 'delete', label: 'Delete', resource: ResourceCode.Agents, action: ActionCode.Delete },
            ];
        case 'surface':
            if (node.ownerAgentId == null) {
                return [
                    { id: 'duplicate', label: 'Duplicate', resource: ResourceCode.Surfaces, action: ActionCode.Create },
                    { id: 'delete', label: 'Delete', resource: ResourceCode.Surfaces, action: ActionCode.Delete },
                ];
            }
            if (node.locked) {
                return [
                    { id: 'duplicate', label: 'Duplicate', resource: ResourceCode.Surfaces, action: ActionCode.Create },
                    { id: 'delete', label: 'Delete', resource: ResourceCode.Surfaces, action: ActionCode.Delete },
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
