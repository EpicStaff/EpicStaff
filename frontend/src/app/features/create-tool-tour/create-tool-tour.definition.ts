import { inject } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import type { TourDefinition } from '../../core/guided-tour';
import { TOUR_PROGRESS_STORE } from '../../core/guided-tour';
import { PermissionsService } from '../../services/auth/permissions.service';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CreateCustomToolTourActions } from './create-tool-tour-actions.service';
import { CREATE_TOOL_TOUR_ANCHORS, CREATE_TOOL_TOUR_KEY } from './create-tool-tour-anchors';

export { CREATE_TOOL_TOUR_KEY };

const AGENTS_URL = '/agents';
const AGENTS_TOOLS_SECTION_URL = '/agents?section=tools';

/**
 * Time to wait for a target that appears only after a user action (the Agents page loading, the add menu opening,
 * the new tool's pane, a row being added). Past this, the step shows in the centre with nothing highlighted.
 */
const TARGET_WAIT_MS = 1500;

/**
 * The Create Tool tour: from the Agents item in the app navigation to a new custom tool in the Agents page's Tools
 * section — its name, description, one Agent value and the Python code. The pane saves as the user edits, so there is
 * no save step. Tools permissions are needed (Read + Create) and Quick Start must be done.
 *
 * Registered with provideGuidedTours(), which runs this in an injection context.
 */
export function createCreateCustomToolTour(): TourDefinition {
    const permissionsService = inject(PermissionsService);
    const tourProgressStore = inject(TOUR_PROGRESS_STORE);
    const tourActions = inject(CreateCustomToolTourActions);

    return {
        key: CREATE_TOOL_TOUR_KEY,
        label: 'Create Tool',
        // Matches the Tools section's `tools` icon.
        icon: 'tools',
        autoStart: 'manual',
        isAvailable: () =>
            permissionsService.can(ResourceCode.Tools, ActionCode.Read) &&
            permissionsService.can(ResourceCode.Tools, ActionCode.Create) &&
            tourProgressStore.completedTourKeys().has(QUICK_START_TOUR_KEY),
        steps: [
            {
                id: 'welcome',
                floating: 'center',
                content: {
                    title: 'Create your first custom tool',
                    body: [
                        'Custom tools are Python functions you give your agents to call. They take arguments from the agent, call APIs and return data your flow uses downstream.',
                    ],
                },
            },
            {
                id: 'open-agents',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.sidenavAgents, side: 'right' },
                content: {
                    title: 'Open Agents',
                    body: [
                        'Click Agents in the navigation. Your tools live in its Tools section — the custom ones you build, the built-in ones that ship with EpicStaff, and the MCP ones you connect.',
                    ],
                },
                // Moving on waits until the Agents page shows; the item's own link is followed (by path), so an
                // unsaved-changes question is asked once.
                advance: {
                    kind: 'navigation',
                    url: AGENTS_TOOLS_SECTION_URL,
                    followNavigationsInto: AGENTS_URL,
                    onTargetClick: true,
                },
                showProgress: true,
            },
            {
                id: 'add-tool',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.addTool, side: 'right', waitMs: TARGET_WAIT_MS },
                content: { title: 'Add a tool', body: ['Press + to add a tool.'] },
                // The sidenav link carries no `section=tools`, and an already open Agents page ignores a new query:
                // reveal the section here so its "+" is on screen however the user arrived.
                onEnter: () => tourActions.revealToolsSection(),
                // Before the target: the section header's "+" stops its click from bubbling to the document. The next
                // step waits for the menu's Python row.
                advance: { kind: 'target-click', timing: 'before-target' },
                buttons: { next: { label: 'Next', clicksTarget: true } },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'choose-python',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.addPythonTool, side: 'right', waitMs: TARGET_WAIT_MS },
                content: {
                    title: 'Choose Python',
                    body: [
                        'Python starts a custom tool you write yourself. MCP connects a tool from an MCP server instead.',
                    ],
                },
                advance: { kind: 'target-click', timing: 'after-target' },
                // Close the menu, or its full-screen backdrop catches the next click on "+".
                back: { toStep: 'add-tool', onPress: () => tourActions.closeExplorerMenu() },
                buttons: { next: { label: 'Next', clicksTarget: true } },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'name',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.nameField, side: 'bottom', waitMs: TARGET_WAIT_MS },
                content: {
                    title: 'Name your tool',
                    body: [
                        'Give it a short, descriptive name. Agents see this name when they choose a tool to call, so make it tell them what the tool does.',
                    ],
                },
                // The menu is gone once Python was picked; Back reopens it from the "+".
                back: { toStep: 'add-tool' },
                buttons: { next: { label: 'Next', enabledWhen: () => tourActions.hasName() } },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'description',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.description, side: 'bottom' },
                content: {
                    title: 'Describe what the tool does',
                    body: [
                        'Open Description and write a sentence or two. The agent reads it to decide when to call the tool — a clear description means fewer wrong calls.',
                    ],
                },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'agent-values',
                // Not interactive: adding a row belongs to the next step.
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.agentValuesSection, side: 'top', interactive: false },
                content: {
                    title: 'Agent values',
                    body: [
                        "The agent fills these in each time it calls the tool — think of them as the tool's call arguments. Use them for values the agent decides at runtime, like a search query or the id of a record it just read.",
                    ],
                },
                // Skip "+" when a row already exists (e.g. coming Back from the row steps), so no empty row is added.
                advance: {
                    kind: 'goto',
                    resolve: () => (tourActions.hasAgentValue() ? 'value-name' : 'add-agent-value'),
                },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'add-agent-value',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.agentValuesAddButton, side: 'left' },
                content: { title: 'Add an agent value', body: ['Press + to add one.'] },
                advance: { kind: 'target-click', timing: 'after-target' },
                buttons: { next: { label: 'Next', clicksTarget: true } },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'value-name',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.agentValueName, side: 'bottom', waitMs: TARGET_WAIT_MS },
                content: {
                    title: 'Give the value a name',
                    body: [
                        'Name it the way the Python function will read it — this is the keyword argument your code receives.',
                    ],
                },
                // Adding a row cannot be undone from here; Back goes to the step before the "+".
                back: { toStep: 'agent-values' },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'value-type',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.agentValueType, side: 'bottom' },
                content: {
                    title: 'Pick a type',
                    body: [
                        "Choose the value's type: string, number, boolean or array. Keep string for this walkthrough.",
                    ],
                },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'value-required',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.agentValueRequired, side: 'bottom' },
                content: {
                    title: 'Mark it required',
                    body: [
                        'Turn it on if the agent must always send this value. Leave it off and the agent may skip it.',
                    ],
                },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'python-code',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.pythonEditor, side: 'top' },
                content: {
                    title: 'The Python that runs',
                    body: [
                        "Write the function the agent calls. It receives the values you declared above as keyword arguments and returns a value the agent sees as the tool's result. Your tool saves itself as you edit — the status at the top shows when it is saved.",
                    ],
                },
                buttons: { next: 'Finish' },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
        ],
    };
}
