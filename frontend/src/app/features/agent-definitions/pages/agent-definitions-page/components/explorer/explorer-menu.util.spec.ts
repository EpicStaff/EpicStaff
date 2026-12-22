import { ActionCode, ResourceCode } from '@shared/models';

import { Surface } from '../../../../models/surface.model';
import { BranchTreeNode } from '../../../../models/tree-node.model';
import { ExplorerMenuItem } from './explorer-context-menu/explorer-menu.model';
import {
    agentsSectionMenuItems,
    canDuplicateAgent,
    gateSelectionMenuItems,
    isTreeNodeMenuItemAllowed,
    toolMenuItems,
    toolsSectionMenuItems,
    treeNodeMenuItems,
} from './explorer-menu.util';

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

describe('isTreeNodeMenuItemAllowed', () => {
    const readerNode: BranchTreeNode = { kind: 'agent', agentId: READER, label: 'Invoice Reader', children: [] };

    it.each([
        { case: 'without Edit or Delete hides Delete', actions: [ActionCode.Read, ActionCode.Export], delete: false },
        { case: 'with Delete shows Delete', actions: [ActionCode.Read, ActionCode.Delete], delete: true },
    ])('judges an agent row on that agent: an agent $case, whatever the role grants', ({ actions, delete: shown }) => {
        const everything = { can: (): boolean => true };
        const agents = [{ id: READER, entity_actions_allowed: actions }];

        const labels = treeNodeMenuItems(readerNode)
            .filter((item) => isTreeNodeMenuItemAllowed(readerNode, item, [], everything, agents))
            .map((item) => item.label);

        expect(labels.includes('Delete')).toBe(shown);
    });

    it('offers "Detach from agent" only when the owner agent allows Edit', () => {
        const surfaceNode: BranchTreeNode = {
            kind: 'surface',
            surfaceId: 20,
            ownerAgentId: READER,
            label: 'Inbox',
        };
        const everything = { can: (): boolean => true };
        const detachOffered = (actions: ActionCode[]): boolean =>
            treeNodeMenuItems(surfaceNode)
                .filter((item) =>
                    isTreeNodeMenuItemAllowed(surfaceNode, item, [], everything, [
                        { id: READER, entity_actions_allowed: actions },
                    ])
                )
                .some((item) => item.label === 'Detach from agent');

        expect(detachOffered([ActionCode.Read])).toBe(false);
        expect(detachOffered([ActionCode.Read, ActionCode.Update])).toBe(true);
    });
});

const labels = (items: ExplorerMenuItem[]) => items.map((item) => item.label);

// Import and export come first in every section's ⋮.
describe("a section's ⋮", () => {
    it.each([
        {
            section: 'Tools',
            items: toolsSectionMenuItems(0, true),
            expected: ['Import', 'Export…', 'Select all', 'Labels…', 'Delete selected', 'Delete all unused'],
        },
        {
            section: 'Agents',
            items: agentsSectionMenuItems(0),
            expected: ['Import', 'Export…', 'Labels…', 'Delete selected'],
        },
    ])('lists $expected in $section', ({ items, expected }) => {
        expect(labels(items)).toEqual(expected);
    });

    it.each([
        { selected: 2, hasExportableTools: true, disabled: [] },
        { selected: 2, hasExportableTools: false, disabled: ['tool-export'] },
        { selected: 0, hasExportableTools: true, disabled: ['labels', 'delete-selected'] },
    ])(
        'disables $disabled in Tools with $selected picked and exportable tools: $hasExportableTools',
        ({ selected, hasExportableTools, disabled }) => {
            const items = toolsSectionMenuItems(selected, hasExportableTools);

            expect(items.filter((item) => item.disabled).map((item) => item.id)).toEqual(disabled);
        }
    );
});

describe("a row's ⋮", () => {
    const agent: BranchTreeNode = { kind: 'agent', agentId: READER, label: 'Closer', children: [] };
    const sharedSurface: BranchTreeNode = { kind: 'surface', surfaceId: 10, label: 'CRM access', locked: false };
    const ownedSurface: BranchTreeNode = {
        kind: 'surface',
        surfaceId: 12,
        label: 'Qualify in chat',
        ownerAgentId: READER,
        locked: true,
    };

    it.each<[string, ExplorerMenuItem[]]>([
        ['an agent', treeNodeMenuItems(agent)],
        ['a shared surface', treeNodeMenuItems(sharedSurface)],
        ["an agent's own surface", treeNodeMenuItems(ownedSurface)],
        ['a tool', toolMenuItems(false, null)],
    ])('marks only Delete as dangerous on %s, and offers no Labels…', (_row, items) => {
        expect(labels(items.filter((item) => item.danger))).toEqual(['Delete']);
        expect(items.map((item) => item.id)).not.toContain('labels');
    });
});

// "Labels…" edits each selected item and "Delete selected" deletes each one: both are judged on every selected item.
describe("a section's ⋮ on a selection", () => {
    const everything = { can: (): boolean => true };
    const onlyView = { can: (_resource: ResourceCode, action: ActionCode): boolean => action === ActionCode.Read };
    const EDIT_AND_DELETE = [ActionCode.Read, ActionCode.Update, ActionCode.Delete];

    /** The reason each item of the Tools ⋮ is refused for, by id; items without one are left out. */
    function refusals(
        selected: { entity_actions_allowed?: ActionCode[] }[],
        role: { can: (resource: ResourceCode, action: ActionCode) => boolean }
    ): Record<string, string> {
        const items = gateSelectionMenuItems(toolsSectionMenuItems(selected.length, true), selected, role);
        return Object.fromEntries(
            items.filter((item) => item.disabledReason).map((item) => [item.id, item.disabledReason!])
        );
    }

    it('refuses each action some selected items do not allow, telling how many, whatever the role grants', () => {
        const reasons = refusals(
            [
                { entity_actions_allowed: EDIT_AND_DELETE },
                { entity_actions_allowed: [ActionCode.Read, ActionCode.Update] },
                { entity_actions_allowed: [ActionCode.Read] },
            ],
            everything
        );

        expect(Object.keys(reasons).sort()).toEqual(['delete-selected', 'labels']);
        expect(reasons['labels']).toContain('1');
        expect(reasons['delete-selected']).toContain('2');
    });

    it.each([
        {
            case: 'every selected item allows Edit and Delete, to a role with only View',
            selected: [{ entity_actions_allowed: EDIT_AND_DELETE }, { entity_actions_allowed: EDIT_AND_DELETE }],
            role: onlyView,
            refused: [],
        },
        {
            case: 'the items were loaded without their actions: the role decides',
            selected: [{}, {}],
            role: onlyView,
            refused: ['delete-selected', 'labels'],
        },
    ])('refuses $refused when $case', ({ selected, role, refused }) => {
        expect(Object.keys(refusals(selected, role)).sort()).toEqual(refused);
    });
});
