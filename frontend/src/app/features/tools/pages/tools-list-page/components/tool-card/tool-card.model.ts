import type { ActionCode } from '@shared/models';

/**
 * Feature-agnostic view-model consumed by ToolCardComponent. Each list
 * (custom-tools, mcp-tools) maps its DTOs into this shape so the card stays
 * decoupled from backend types.
 */
export type ToolKind = 'custom' | 'mcp';

export const ToolCardIcon: Record<ToolKind, string> = {
    custom: 'python',
    mcp: 'hub',
};

export interface ToolCardVM {
    id: number;
    kind: ToolKind;
    name: string;
    description: string;
    labelIds: number[];
    favorite: boolean;
    builtIn: boolean;
    /** Why the tool cannot be duplicated by this user; absent when it can. */
    copyBlockedReason?: string;
    /** The user's own actions on the tool; absent on one loaded without them (the role decides). */
    entity_actions_allowed?: ActionCode[];
    agentSurfaceUsage?: number;
    sharedSurfaceUsage?: number;
    inlineSurfaceUsage?: number;
    unused?: boolean;
}

export type ToolCardMenuAction =
    | 'duplicate'
    | 'export'
    | 'show_used_places'
    | 'view_details'
    | 'who_has_access'
    | 'delete';

export interface ToolCardMenuActionEvent {
    tool: ToolCardVM;
    action: ToolCardMenuAction;
    /**
     * The card's ⋮ button when the action was chosen from its menu — a dialog the action opens should
     * close back to it, as the focused menu item dies with the menu. Absent for the usage chip.
     */
    trigger?: HTMLElement;
}
