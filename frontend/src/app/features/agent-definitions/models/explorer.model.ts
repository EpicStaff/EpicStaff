import { ResourceCode } from '@shared/models';

import { ToolKind } from '../../tools/pages/tools-list-page/components/tool-card/tool-card.model';

export type ExplorerSectionId = 'agents' | 'surfaces' | 'tools' | 'knowledge';

/** Which agent detail sections a selection opens: both, or one with the other collapsed. */
export type AgentFocus = 'all' | 'instructions' | 'surfaces';

export type AgentSelection = { kind: 'agent'; id: number; focus: AgentFocus };

export type ExplorerSelection =
    | AgentSelection
    | { kind: 'surface'; id: number; ownerAgentId?: number }
    | { kind: 'agent-doc'; id: number; instructionIndex: number }
    /** A new agent or shared surface; created with `labelIds` (the labels ticked in its section's filter). */
    | { kind: 'draft-agent'; id: null; labelIds: number[] }
    | { kind: 'draft-surface'; id: null; labelIds: number[] }
    | { kind: 'tool'; toolKind: ToolKind; id: number }
    /** A new tool being written in the pane; created on its first valid autosave, then given `labelIds`. */
    | { kind: 'draft-tool'; toolKind: ToolKind; labelIds: number[] }
    | { kind: null; id: null };

export const NO_SELECTION: ExplorerSelection = { kind: null, id: null };

export interface ExplorerSectionDef {
    id: ExplorerSectionId;
    headerLabel: string;
    filterLabel: string;
    resourceCode: ResourceCode;
    locked?: boolean;
}

export const EXPLORER_SECTIONS: ExplorerSectionDef[] = [
    { id: 'agents', headerLabel: 'Agents', filterLabel: 'Agent', resourceCode: ResourceCode.Agents, locked: true },
    {
        id: 'surfaces',
        headerLabel: 'Shared Surfaces',
        filterLabel: 'Shared Surfaces',
        resourceCode: ResourceCode.Surfaces,
    },
    { id: 'tools', headerLabel: 'Tools', filterLabel: 'Tools', resourceCode: ResourceCode.Tools },
];

/** Locked sections come first in EXPLORER_SECTIONS and stay on top of the explorer; no section moves above them. */
export const LOCKED_SECTION_COUNT = EXPLORER_SECTIONS.filter((section) => section.locked).length;
