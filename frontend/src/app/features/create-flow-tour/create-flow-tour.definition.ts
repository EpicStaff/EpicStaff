import { inject } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import type { TourDefinition } from '../../core/guided-tour';
import { TOUR_PROGRESS_STORE } from '../../core/guided-tour';
import { PermissionsService } from '../../services/auth/permissions.service';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CreateFlowTourActions } from './create-flow-tour-actions.service';
import { CREATE_FLOW_TOUR_ANCHORS } from './create-flow-tour-anchors';

export const CREATE_FLOW_TOUR_KEY = 'create-flow';

const FLOWS_URL = '/flows';
// The /flows route redirects to the last visited tab, defaulting to /flows/my. The `navigation` advance uses exact
// path matching, so step 2 must target the redirected URL and allow the intermediate /flows via followNavigationsInto.
const FLOWS_DEFAULT_TAB_URL = '/flows/my';

/**
 * Time to wait for a target that appears only after a user action (the Flows page loading, the editor rendering
 * after the create dialog closes). Past this, the step shows in the centre with nothing highlighted.
 */
const TARGET_WAIT_MS = 1500;

/**
 * The Create Flow tour: from the Flows item in the app navigation to a new flow, its canvas, Run button and the way
 * back to the flows list. Registered with provideGuidedTours(), which runs this in an injection context.
 */
export function createCreateFlowTour(): TourDefinition {
    const permissionsService = inject(PermissionsService);
    const tourProgressStore = inject(TOUR_PROGRESS_STORE);
    const tourActions = inject(CreateFlowTourActions);

    return {
        key: CREATE_FLOW_TOUR_KEY,
        label: 'Create Flow',
        icon: 'flows',
        autoStart: 'manual',
        // The tour opens the Flows page, creates a flow there and edits it. Offered only once Quick Start is done:
        // running the flow uses the default models Quick Start sets up.
        isAvailable: () =>
            permissionsService.can(ResourceCode.Flows, ActionCode.Read) &&
            permissionsService.can(ResourceCode.Flows, ActionCode.Create) &&
            permissionsService.can(ResourceCode.Flows, ActionCode.Update) &&
            tourProgressStore.completedTourKeys().has(QUICK_START_TOUR_KEY),
        steps: [
            {
                id: 'welcome',
                content: {
                    title: 'Create your first flow',
                    titleEmoji: '🧩',
                    body: [
                        'A flow is a visual representation of a workflow that consists of interconnected nodes, each responsible for performing a specific operation. It defines the execution logic, data flow, and sequence of operations between nodes to automate complex processes.',
                        "We'll create one and show you around the editor.",
                    ],
                },
                floating: 'bottom-start',
                buttons: { next: 'Get started', skip: 'Skip' },
            },
            {
                id: 'open-flows',
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.sidenavFlows, side: 'right' },
                content: { title: 'Open Flows', body: ['Click Flows in the navigation. All your flows live here.'] },
                // A phone keeps the app navigation closed, and an app shows its own navigation instead, so the item
                // cannot be pointed at; Next still opens Flows.
                fallbackContent: { title: 'Open Flows', body: ['Press Next to open Flows.'] },
                // Moving on waits until the Flows page shows: leaving the current page may first ask about unsaved
                // changes, and the user may choose to stay. The item's own link is followed, so that is asked once.
                advance: {
                    kind: 'navigation',
                    url: FLOWS_DEFAULT_TAB_URL,
                    followNavigationsInto: FLOWS_URL,
                    onTargetClick: true,
                },
                showProgress: true,
            },
            {
                id: 'create-flow',
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.createFlow, side: 'bottom', waitMs: TARGET_WAIT_MS },
                content: {
                    title: 'Create a flow',
                    body: [
                        'Click Create flow to open the dialog. You give the flow a name there; once you submit it, the new flow opens in the editor.',
                    ],
                },
                // Advance once the dialog is open — the tour-side Next proxies to the Create flow button's click.
                advance: { kind: 'anchor-appears', anchor: CREATE_FLOW_TOUR_ANCHORS.createFlowDialog },
                buttons: { next: { label: 'Next', clicksTarget: true } },
                // routeScope would end the tour on any sibling tab (/flows/my vs /flows/templates) because the
                // engine matches the path exactly. The Create flow button is the same across tabs, so leave it open.
                showProgress: true,
            },
            {
                id: 'create-flow-dialog',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.createFlowDialog,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Name your flow',
                    body: [
                        'Give the flow a name, then press Create. Labels and the description are optional — you can edit them later.',
                    ],
                },
                advance: { kind: 'anchor-appears', anchor: CREATE_FLOW_TOUR_ANCHORS.runButton },
                back: { toStep: 'create-flow', onPress: () => tourActions.closeCreateFlowDialog() },
                buttons: { next: false },
                showProgress: true,
            },
            {
                id: 'editor-welcome',
                content: {
                    title: 'This is the flow editor',
                    body: [
                        'The canvas is where you build your flow — drop nodes onto it and connect them to shape what the flow does.',
                        'Right-click the canvas or use keyboard shortcuts to open the node menu and add one.',
                    ],
                },
                // The dialog is gone by now; Back would point at it, so there is nothing meaningful to go back to.
                buttons: { back: false },
                showProgress: true,
            },
            {
                id: 'domain',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.domainButton,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                    interactive: false,
                },
                content: {
                    title: 'Set up your inputs',
                    body: ['Domain opens a dialog where you define the variables your flow reads and writes.'],
                },
                showProgress: true,
            },
            {
                id: 'flow-settings',
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.flowSettingsButton, side: 'bottom', interactive: false },
                content: {
                    title: 'Flow settings',
                    body: [
                        'The gear opens display options for the canvas like the connection options or what each node shows.',
                    ],
                },
                showProgress: true,
            },
            {
                id: 'save',
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.saveButton, side: 'bottom', interactive: false },
                content: {
                    title: 'Save and version your flow',
                    body: [
                        'Flows do not save automatically. Click Save to persist your changes.',
                        'The chevron next to it opens a menu where you can manage flow versions or export a flow.',
                    ],
                },
                showProgress: true,
            },
            {
                id: 'save-status',
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.saveStatus, side: 'bottom', interactive: false },
                content: {
                    title: 'Save status',
                    body: [
                        "This chip shows whether your changes are saved. It flips to 'Unsaved changes' as you edit, and back once Save syncs them to the server.",
                    ],
                },
                showProgress: true,
            },
            {
                id: 'run',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.runButton,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                    interactive: false,
                },
                content: {
                    title: 'Run your flow',
                    body: [
                        'When your flow is ready, click Run to execute it. Running saves any unsaved changes first, and results stream into the sessions panel.',
                    ],
                },
                showProgress: true,
            },
            {
                id: 'sessions',
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.sessionsButton, side: 'bottom', interactive: false },
                content: {
                    title: 'Sessions',
                    body: [
                        'Open the sessions panel to see past runs and watch live execution messages and node outputs.',
                    ],
                },
                showProgress: true,
            },
            {
                id: 'back-to-list',
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.backToList, side: 'bottom', interactive: false },
                content: { title: 'Back to your flows', body: ['Use this arrow to return to the flows list.'] },
                showProgress: true,
            },
            {
                id: 'done',
                content: {
                    title: "You're ready to build",
                    body: [
                        'Add, configure and wire nodes, then run your flow.',
                        'You can replay this tour any time from Help in the sidebar.',
                    ],
                },
                buttons: { next: 'Finish', back: false },
            },
        ],
    };
}
