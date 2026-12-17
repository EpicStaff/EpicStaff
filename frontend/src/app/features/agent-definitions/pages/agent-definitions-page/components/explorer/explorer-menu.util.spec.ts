import { ActionCode, ResourceCode } from '@shared/models';

import { Surface } from '../../../../models/surface.model';
import { BranchTreeNode } from '../../../../models/tree-node.model';
import { canDuplicateAgent, LABELS_MENU_ACTION, toolsSectionListItems, treeNodeMenuItems } from './explorer-menu.util';

// Only agents and shared surfaces carry labels; the server refuses labels on an owned surface.
describe('treeNodeMenuItems "Labels…"', () => {
    it.each<[string, BranchTreeNode, boolean]>([
        ['an agent', { kind: 'agent', agentId: 5, label: 'Closer', children: [] }, true],
        ['a shared surface', { kind: 'surface', surfaceId: 10, label: 'CRM access', locked: false }, true],
        [
            "an agent's own surface",
            { kind: 'surface', surfaceId: 12, label: 'Qualify in chat', ownerAgentId: 5, locked: true },
            false,
        ],
        [
            'a shared surface shown under an agent',
            { kind: 'surface', surfaceId: 10, label: 'CRM access', ownerAgentId: 5, locked: false },
            false,
        ],
    ])('is offered on %s: %s', (_description, node, offered) => {
        expect(treeNodeMenuItems(node).some((item) => item.id === LABELS_MENU_ACTION)).toBe(offered);
    });
});

const AGENT_CREATE = `${ResourceCode.Agents}:${ActionCode.Create}`;
const SURFACE_CREATE = `${ResourceCode.Surfaces}:${ActionCode.Create}`;

/** A user holding exactly the given `resource:action` permissions. */
const userWith = (...granted: string[]) => ({
    can: (resource: ResourceCode, action: ActionCode): boolean => granted.includes(`${resource}:${action}`),
});

const READER = 3;
const OTHER_AGENT = 4;

function surfaceOwnedBy(id: number, ownerAgentId: number | null): Surface {
    return { id, name: `Surface ${id}`, labels: [], owner_agent: ownerAgentId } as Partial<Surface> as Surface;
}

describe('canDuplicateAgent', () => {
    it.each<[string, Surface[], string[], boolean]>([
        ['an agent owning no surface, with Agents:Create', [], [AGENT_CREATE], true],
        ['an agent owning no surface, without Agents:Create', [], [SURFACE_CREATE], false],
        [
            'an agent owning a surface, with Agents:Create and Surfaces:Create',
            [surfaceOwnedBy(20, READER)],
            [AGENT_CREATE, SURFACE_CREATE],
            true,
        ],
        ['an agent owning a surface, without Surfaces:Create', [surfaceOwnedBy(20, READER)], [AGENT_CREATE], false],
        ['an agent owning a surface, without Agents:Create', [surfaceOwnedBy(20, READER)], [SURFACE_CREATE], false],
        [
            'only shared surfaces and surfaces of another agent, without Surfaces:Create',
            [surfaceOwnedBy(20, null), surfaceOwnedBy(21, OTHER_AGENT)],
            [AGENT_CREATE],
            true,
        ],
    ])('%s', (_description, surfaces, granted, expected) => {
        expect(canDuplicateAgent(READER, surfaces, userWith(...granted))).toBe(expected);
    });
});

describe('toolsSectionListItems', () => {
    it.each([
        { hasExportableTools: true, disabled: [] },
        { hasExportableTools: false, disabled: ['tool-export'] },
    ])('with exportable tools: $hasExportableTools, disables $disabled', ({ hasExportableTools, disabled }) => {
        const { before, after } = toolsSectionListItems(hasExportableTools);

        expect(before.map((item) => item.id)).toEqual(['tool-select-all', 'tool-import', 'tool-export']);
        expect(after.map((item) => item.id)).toEqual(['tool-delete-unused']);
        expect([...before, ...after].filter((item) => item.disabled).map((item) => item.id)).toEqual(disabled);
    });
});
