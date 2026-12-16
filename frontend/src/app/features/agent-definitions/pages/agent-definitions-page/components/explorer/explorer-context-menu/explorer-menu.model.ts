import { ActionCode, ResourceCode } from '@shared/models';

import { BranchTreeNode } from '../../../../../models/tree-node.model';

export interface ExplorerMenuItem {
    id: string;
    label: string;
    resource: ResourceCode;
    action: ActionCode;
    disabled?: boolean;
    danger?: boolean;
    /** The item only expands these; picking one of them is the action. */
    children?: ExplorerMenuItem[];
}

export interface ExplorerMenuPosition {
    x: number;
    y: number;
}

/** A section header's ⋮ (Agents, Shared Surfaces, Tools), or the Tools section header's "+". */
export interface SectionHeaderMenuSubject {
    kind: 'section-header';
    section: 'agents' | 'surfaces' | 'tools';
}

/** What an explorer menu was opened on. */
export type ExplorerMenuSubject = BranchTreeNode | SectionHeaderMenuSubject;
