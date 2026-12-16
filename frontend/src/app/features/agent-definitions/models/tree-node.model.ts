import { ToolKind } from '../../tools/pages/tools-list-page/components/tool-card/tool-card.model';

export type BranchTreeNode =
    | BranchGroupNode
    | BranchSurfaceNode
    | BranchAgentNode
    | BranchAgentDocNode
    | BranchToolNode;

export interface BranchGroupNode {
    kind: 'group';
    id: string;
    label: string;
    icon?: string;
    children: BranchTreeNode[];
    defaultExpanded?: boolean;
    /** Shown after the label, e.g. a number of items. */
    count?: number;
}

export interface BranchSurfaceNode {
    kind: 'surface';
    surfaceId: number;
    label: string;
    locked?: boolean;
    shared?: boolean;
    ownerAgentId?: number;
}

export interface BranchAgentNode {
    kind: 'agent';
    agentId: number;
    label: string;
    children: BranchTreeNode[];
}

/** One entry of an agent's `instruction_list`, identified by its position (names change on rename). */
export interface BranchAgentDocNode {
    kind: 'agent-doc';
    agentId: number;
    instructionIndex: number;
    label: string;
}

/** A Python or MCP tool in the Tools section's list. */
export interface BranchToolNode {
    kind: 'tool';
    toolKind: ToolKind;
    toolId: number;
    label: string;
    description: string;
    builtIn: boolean;
}

export function nodeKey(node: BranchTreeNode): string {
    switch (node.kind) {
        case 'group':
            return `group:${node.id}`;
        case 'surface':
            return `surface:${node.ownerAgentId ?? 'shared'}:${node.surfaceId}`;
        case 'agent':
            return `agent:${node.agentId}`;
        case 'agent-doc':
            return `agent-doc:${node.agentId}:${node.instructionIndex}`;
        case 'tool':
            return `tool:${node.toolKind}:${node.toolId}`;
    }
}
