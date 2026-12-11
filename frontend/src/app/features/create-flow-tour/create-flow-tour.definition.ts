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
                // `goto` back to this step short-circuits the engine's post-onPress moveOn, so a Next that triggers
                // the submit does NOT advance the tour until the backend confirms the creation. The real advance
                // happens from `notifyCreateFlowSubmitting` on the dialog's success path — both for Next and for a
                // direct Create button click. On an HTTP error the dialog stays open with its inline message and the
                // tour stays on this step, so the user can fix the name and press Next again.
                advance: { kind: 'goto', resolve: () => 'create-flow-dialog' },
                back: { toStep: 'create-flow', onPress: () => tourActions.closeCreateFlowDialog() },
                buttons: {
                    next: {
                        label: 'Next',
                        enabledWhen: () => tourActions.flowNameIsValid(),
                        onPress: () => tourActions.submitCreateFlowDialog(),
                    },
                },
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
                id: 'open-node-palette',
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.canvas, side: 'top' },
                content: {
                    title: 'Add your first node',
                    body: ['Right-click anywhere on the canvas to open the node palette.'],
                },
                // The context menu appearing is the advance signal. `requireTransition` so a menu already open from
                // user fiddling does not skip the step — the user has to open it while the step is current. Next is
                // hidden: the menu-opening gesture is the only way forward, so showing Next would suggest a shortcut
                // that does not exist.
                advance: {
                    kind: 'anchor-appears',
                    anchor: CREATE_FLOW_TOUR_ANCHORS.contextMenu,
                    requireTransition: true,
                },
                buttons: { next: false },
                // The step highlights the canvas and waits on the context menu opening; nothing in the editor chrome
                // (Domain / Settings dialogs, Extract / Export / Add files) should pull focus or mutate state while
                // the user looks for the right-click gesture.
                onEnter: () => tourActions.setEditorChromeLocked(true),
                onLeave: () => tourActions.setEditorChromeLocked(false),
                showProgress: true,
            },
            {
                id: 'explore-node-palette',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.contextMenu,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'The node palette',
                    body: [
                        'Each entry here is a node type you can drop on the canvas — Python for code, agents and tasks for LLM work, triggers to start a flow, and so on.',
                        'Press Next and we will add a Python node.',
                    ],
                },
                // Freeze the palette for this orientation step: a click on Python here would create the node and
                // skip past `pick-python-node`. The engine's `interactive: false` shield does not reliably catch
                // these clicks (the context menu lives in a CDK overlay pane with its own stacking context), so the
                // block lives at the app surface via a facade signal the context menu reads.
                onEnter: () => tourActions.setPaletteSelectionLocked(true),
                onLeave: () => tourActions.setPaletteSelectionLocked(false),
                // Back to `open-node-palette` wants the menu closed so the "right-click to open" copy lines up with
                // the view again.
                back: {
                    toStep: 'open-node-palette',
                    onPress: () => tourActions.closeContextMenu(),
                },
                showProgress: true,
            },
            {
                id: 'pick-python-node',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.pythonNodeMenuItem,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Pick a Python node',
                    body: [
                        'Click Python to drop a Python node on the canvas. It runs the code you give it when the flow reaches this step.',
                    ],
                },
                // Advance once a Python node is on the canvas.
                advance: {
                    kind: 'anchor-appears',
                    anchor: CREATE_FLOW_TOUR_ANCHORS.pythonNodeOnCanvas,
                    requireTransition: true,
                },
                // No Next: the only valid move is a click on Python in the palette, which drops a node and advances.
                // A Next button here would skip past the Python node being created.
                buttons: { next: false },
                // Back goes to the palette-overview step; the menu is still open, so no side effect is needed.
                back: { toStep: 'explore-node-palette' },
                showProgress: true,
            },
            {
                id: 'open-node-settings',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.pythonNodeOnCanvas,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Open its settings',
                    body: ['Click the Python node to open its settings panel on the right.'],
                },
                advance: {
                    kind: 'anchor-appears',
                    anchor: CREATE_FLOW_TOUR_ANCHORS.nodeSettingsPanel,
                    requireTransition: true,
                },
                // No Next: a click on the node is the only way forward — it opens the settings panel and advances.
                buttons: { next: false },
                // The Python node is referenced by every step from here through `connect-nodes`; a stray Delete or
                // trash-chip click would break all of them, so lock deletion for the whole stretch.
                onEnter: () => tourActions.setNodeDeletionLocked(true),
                onLeave: () => tourActions.setNodeDeletionLocked(false),
                // Back removes the node we created and reopens the palette.
                back: {
                    toStep: 'pick-python-node',
                    onPress: () => {
                        tourActions.removeLatestPythonNode();
                        tourActions.openContextMenuAtDefaultPosition();
                    },
                },
                showProgress: true,
            },
            {
                id: 'node-settings-fields',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.nodeSettingsPanel,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Configure the node',
                    body: [
                        'This panel is where a node is configured. We will walk through the main pieces you need for a Python node — press Next to go through them one by one.',
                    ],
                },
                // The panel is locked for the whole walkthrough (this step and the four field-specific sub-steps):
                // editing fields or closing the panel mid-tour would break the step sequence. `onLeave` unlocks only
                // when transitioning into or out of the walkthrough group — between adjacent steps the next `onEnter`
                // flips it straight back on.
                onEnter: () => {
                    tourActions.setPanelSelectionLocked(true);
                    tourActions.setNodeDeletionLocked(true);
                },
                onLeave: () => {
                    tourActions.setPanelSelectionLocked(false);
                    tourActions.setNodeDeletionLocked(false);
                },
                // Back closes the panel (so the previous step's "click to open" makes sense again) and removes the node
                // so returning to `open-node-settings` lands on a clickable Python node again.
                back: {
                    toStep: 'open-node-settings',
                    onPress: () => tourActions.closeNodeSettingsPanel(),
                },
                showProgress: true,
            },
            {
                id: 'node-settings-name',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.nodeSettingsName,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Name the node',
                    body: [
                        'The node name is a label you pick for this node. Names may repeat — the #N under the name identifies the node uniquely inside the flow.',
                    ],
                },
                onEnter: () => {
                    tourActions.setPanelSelectionLocked(true);
                    tourActions.setNodeDeletionLocked(true);
                },
                onLeave: () => {
                    tourActions.setPanelSelectionLocked(false);
                    tourActions.setNodeDeletionLocked(false);
                },
                back: { toStep: 'node-settings-fields' },
                showProgress: true,
            },
            {
                id: 'node-settings-input-list',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.nodeSettingsInputList,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Input list',
                    body: [
                        'Input list maps flow variables into the arguments your function receives. Each row pairs an argument name on the left with a variable path on the right.',
                    ],
                },
                onEnter: () => {
                    tourActions.setPanelSelectionLocked(true);
                    tourActions.setNodeDeletionLocked(true);
                },
                onLeave: () => {
                    tourActions.setPanelSelectionLocked(false);
                    tourActions.setNodeDeletionLocked(false);
                },
                back: { toStep: 'node-settings-name' },
                showProgress: true,
            },
            {
                id: 'node-settings-output-path',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.nodeSettingsOutputPath,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Output variable path',
                    body: [
                        'Output variable path is where the value your function returns is stored in the flow — nodes can read it later from that path. Leave it empty and the return value is discarded.',
                    ],
                },
                onEnter: () => {
                    tourActions.setPanelSelectionLocked(true);
                    tourActions.setNodeDeletionLocked(true);
                },
                onLeave: () => {
                    tourActions.setPanelSelectionLocked(false);
                    tourActions.setNodeDeletionLocked(false);
                },
                back: { toStep: 'node-settings-input-list' },
                showProgress: true,
            },
            {
                id: 'node-settings-code',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.nodeSettingsCodeEditor,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'The Python editor',
                    body: [
                        'This is where you write the code the node runs. The `main` function is the entry point — its arguments come from the Input list, and whatever it returns lands at the Output variable path.',
                    ],
                },
                onEnter: () => {
                    tourActions.setPanelSelectionLocked(true);
                    tourActions.setNodeDeletionLocked(true);
                },
                onLeave: () => {
                    tourActions.setPanelSelectionLocked(false);
                    tourActions.setNodeDeletionLocked(false);
                },
                back: { toStep: 'node-settings-output-path' },
                showProgress: true,
            },
            {
                id: 'close-node-panel',
                target: {
                    anchor: CREATE_FLOW_TOUR_ANCHORS.nodeSettingsClose,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Close the panel',
                    body: ['Click the X to close the settings panel and get back to the canvas.'],
                },
                advance: { kind: 'target-click', timing: 'after-target' },
                // Next proxies to the X so pressing it closes the panel the same way the target click does. Without
                // this, Next shows but does nothing — `target-click` only advances on an actual click on the X.
                buttons: { next: { label: 'Next', clicksTarget: true } },
                onEnter: () => tourActions.setNodeDeletionLocked(true),
                onLeave: () => tourActions.setNodeDeletionLocked(false),
                // Back reopens the walkthrough's last step — the code editor sub-step — so the user can rewind the tour.
                back: { toStep: 'node-settings-code' },
                showProgress: true,
            },
            {
                id: 'connect-nodes',
                // Bounding-box spotlight across Start + the new Python node is not supported by the engine yet, so
                // highlight the canvas as a whole for now. Follow-up: an engine extension for multi-anchor targets.
                target: { anchor: CREATE_FLOW_TOUR_ANCHORS.canvas, side: 'top' },
                content: {
                    title: 'Connect Start to your node',
                    body: [
                        'Drag from the Start node to the Python node to wire them up. A flow runs along these connections, so this is how Start hands off to the first thing you built.',
                    ],
                },
                // `CreateFlowTourActions` advances via the effect when the Start → latest-Python connection appears.
                // The engine still needs an `advance` entry so Next is hidden; `goto`-to-self pins the step until the
                // connection shows up.
                advance: { kind: 'goto', resolve: () => 'connect-nodes' },
                // The step highlights the canvas as a whole and waits on a wire; nothing in the editor chrome should
                // pull focus or mutate state (opening Domain / Settings dialogs, firing Extract / Export / Add files)
                // while the user looks for the drag path.
                onEnter: () => {
                    tourActions.setNodeDeletionLocked(true);
                    tourActions.setEditorChromeLocked(true);
                },
                onLeave: () => {
                    tourActions.setNodeDeletionLocked(false);
                    tourActions.setEditorChromeLocked(false);
                },
                // Back reopens the settings panel the previous step closed.
                back: {
                    toStep: 'close-node-panel',
                    onPress: () => tourActions.openLatestPythonNodePanel(),
                },
                buttons: { next: false },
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
                // Back undoes the Start → Python connection the previous step made the user draw.
                back: {
                    toStep: 'connect-nodes',
                    onPress: () => tourActions.removeConnectionStartToLatestPython(),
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
