import { inject } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import type { TourDefinition } from '../../core/guided-tour';
import { TOUR_PROGRESS_STORE } from '../../core/guided-tour';
import { PermissionsService } from '../../services/auth/permissions.service';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CreateAgentTourActions } from './create-agent-tour-actions.service';
import { CREATE_AGENT_TOUR_ANCHORS } from './create-agent-tour-anchors';

export const CREATE_AGENT_TOUR_KEY = 'create-agent';

const AGENTS_URL = '/agents';

/**
 * Time to wait for a target that appears only after a user action (the Agents page loading, the draft opening, the
 * new agent's editor). The step shows as soon as it appears; past this, it shows in the centre with nothing
 * highlighted.
 */
const TARGET_WAIT_MS = 1500;

/**
 * The Create Agent tour: from the Agents item in the app navigation to a created agent, its model, instructions and
 * Surfaces. Registered with provideGuidedTours(), which runs this in an injection context.
 */
export function createCreateAgentTour(): TourDefinition {
    const permissionsService = inject(PermissionsService);
    const tourActions = inject(CreateAgentTourActions);
    const tourProgressStore = inject(TOUR_PROGRESS_STORE);

    return {
        key: CREATE_AGENT_TOUR_KEY,
        label: 'Create Agent',
        icon: 'agents',
        autoStart: 'manual',
        // The tour opens the Agents page, creates an agent there and edits it. Offered only once Quick Start is done,
        // so the user already has a provider key and default models to pick from when the agent is created.
        isAvailable: () =>
            permissionsService.can(ResourceCode.Agents, ActionCode.Read) &&
            permissionsService.can(ResourceCode.Agents, ActionCode.Create) &&
            permissionsService.can(ResourceCode.Agents, ActionCode.Update) &&
            tourProgressStore.completedTourKeys().has(QUICK_START_TOUR_KEY),
        steps: [
            {
                id: 'welcome',
                content: {
                    title: 'Create your first agent',
                    titleEmoji: '🤖',
                    body: [
                        'Agents do the work in your flows. Each one has a model to think with, instructions to follow and Surfaces that decide which tools and knowledge it may use.',
                        'We’ll create one together and set it up step by step.',
                    ],
                },
                // If the user had already clicked Create agent and had an unsaved draft open, drop it so `add-agent`
                // starts from a clean Agents page — otherwise its target would already be present and clicking Next
                // would open a second Name field on top of the first. A no-op when the Agents page isn't mounted or
                // has no draft (the normal case).
                onEnter: () => tourActions.discardDraftAgent(),
                buttons: { next: 'Get started', skip: 'Skip' },
            },
            {
                id: 'open-agents',
                target: { anchor: CREATE_AGENT_TOUR_ANCHORS.sidenavAgents, side: 'right' },
                content: { title: 'Open Agents', body: ['Click Agents in the navigation. All your agents live here.'] },
                // A phone keeps the app navigation closed, and an app shows its own navigation instead, so the item
                // cannot be pointed at; Next still opens Agents.
                fallbackContent: { title: 'Open Agents', body: ['Press Next to open Agents.'] },
                // Moving on waits until the Agents page shows: leaving the current page may first ask about unsaved
                // changes, and the user may choose to stay. The item's own link is followed, so that is asked once.
                advance: { kind: 'navigation', url: AGENTS_URL, onTargetClick: true },
                showProgress: true,
            },
            {
                id: 'add-agent',
                target: { anchor: CREATE_AGENT_TOUR_ANCHORS.addAgent, side: 'right', waitMs: TARGET_WAIT_MS },
                content: {
                    title: 'Create an agent',
                    body: ['Click the + next to Agents, or press Next, to start a new one.'],
                },
                // The click opens the draft; the next step waits for its name field. Pressing Next proxies the same
                // click on the Agents section's "+" button (`clicksTarget`), so tour-side Next and a click on the real
                // button behave identically.
                buttons: { next: { label: 'Next', clicksTarget: true } },
                // Before the target: the section header's "+" stops its click from bubbling to the document.
                advance: { kind: 'target-click', timing: 'before-target' },
                // From here on every step points inside the Agents page.
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'name',
                target: { anchor: CREATE_AGENT_TOUR_ANCHORS.agentName, side: 'bottom', waitMs: TARGET_WAIT_MS },
                content: {
                    title: 'Name it',
                    body: [
                        'Type a name, then press Enter, click outside the field, or press Next. The agent is created right away. There is no Save button.',
                    ],
                },
                // Leaving the field only starts the request: the step moves on when the created agent's editor
                // renders, so a failed create leaves the user here to fix the name and try again. Next blurs the field
                // via the facade, which triggers the same autosave as a click outside. The agent detail cancels
                // autosave while the name is empty or a duplicate — its inline error explains why — so the step stays
                // on screen until the user types a usable name. The Next button is gated on the same predicate so a
                // user can tell up front that pressing it would do nothing.
                // Back-navigation from the model step re-enters with the `createdAgent` anchor still on the page; the
                // engine's `enteredViaBack` auto-skips that already-present match, so no explicit flag is needed here.
                buttons: {
                    next: {
                        label: 'Next',
                        onPress: () => tourActions.blurAgentNameInput(),
                        enabledWhen: () => tourActions.canCreateAgent(),
                    },
                    back: false,
                },
                advance: { kind: 'anchor-appears', anchor: CREATE_AGENT_TOUR_ANCHORS.createdAgent },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'model',
                // The agent-name input stays in the DOM after creation (same element, still writable), so Back to
                // `name` lands on the real field and the user can edit the name there as well.
                target: { anchor: CREATE_AGENT_TOUR_ANCHORS.llmConfig, side: 'left', waitMs: TARGET_WAIT_MS },
                content: {
                    title: 'Pick a model',
                    body: ['Choose the AI model this agent thinks with. Changes save automatically.'],
                },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'instructions',
                target: { anchor: CREATE_AGENT_TOUR_ANCHORS.instructions, side: 'top' },
                content: {
                    title: 'Tell it how to work',
                    body: [
                        'Instructions are Markdown documents the agent follows. Write one here, or extract the text from a file.',
                    ],
                },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'surfaces',
                target: { anchor: CREATE_AGENT_TOUR_ANCHORS.surfaces, side: 'top' },
                content: {
                    title: 'Decide where it works',
                    body: [
                        'Surfaces give the agent its tools, files and knowledge collections, separately for flows, chat, voice or every place.',
                    ],
                },
                // The section shows only to those who may read Surfaces.
                fallbackContent: {
                    title: 'Decide where it works',
                    body: ['Surfaces control what an agent can use. Ask an admin for access to set them up.'],
                },
                routeScope: AGENTS_URL,
                showProgress: true,
            },
            {
                id: 'done',
                content: {
                    title: 'Your agent is ready',
                    body: [
                        'Use it in a flow, or come back here any time to refine it.',
                        'You can replay this tour from Help in the sidebar.',
                    ],
                },
                buttons: { next: 'Finish', back: false },
                routeScope: AGENTS_URL,
            },
        ],
    };
}
