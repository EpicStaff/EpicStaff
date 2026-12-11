import { inject } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import type { TourDefinition } from '../../core/guided-tour';
import { TOUR_PROGRESS_STORE } from '../../core/guided-tour';
import { PermissionsService } from '../../services/auth/permissions.service';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CreateCustomToolTourActions } from './create-tool-tour-actions.service';
import { CREATE_TOOL_TOUR_ANCHORS, CREATE_TOOL_TOUR_KEY } from './create-tool-tour-anchors';

export { CREATE_TOOL_TOUR_KEY };

const TOOLS_URL = '/tools';
// `/tools` redirects to the last visited tab, defaulting to `/tools/custom`. The `navigation` advance uses exact
// path matching, so step 2 targets `/tools/custom` and allows the intermediate `/tools` via followNavigationsInto.
// The step's Next button also calls `tourActions.openToolsCustomTab()` to force-navigate there if the sidenav click
// landed on a different tab (e.g. `/tools/mcp` when that was the user's last visited tab).
const TOOLS_DEFAULT_TAB_URL = '/tools/custom';

/**
 * Time to wait for a target that appears only after a user action (the Tools page loading, the dialog opening, a row
 * being added, the breadcrumb home appearing after drilling). Past this, the step shows in the centre with nothing
 * highlighted.
 */
const TARGET_WAIT_MS = 1500;

/**
 * Scrolls the dynamic-table wrapper that owns the first user-input row's Required cell all the way to the right.
 * Walks up from the Required-cell anchor so the right wrapper is picked even with multiple tables on screen (nested
 * drill-in cases). No-op when the anchor is not in the document.
 */
function scrollUserInputTableToRight(): void {
    const cell = document.querySelector<HTMLElement>(`[data-tour="${CREATE_TOOL_TOUR_ANCHORS.userInputRowRequired}"]`);
    const wrapper = cell?.closest<HTMLElement>('.dt__table-wrapper');
    if (!wrapper) return;
    wrapper.scrollLeft = wrapper.scrollWidth;
}

/**
 * The Create Tool tour: walks from the sidenav to a saved custom tool, through the Create Custom Tool dialog's name,
 * description, the three input sections (user / agent / mixed), a single user-input row's cells (name, type, Define
 * fields, description, required), the drilled-in nested fields, the Table/JSON toggle and the Python editor. Twenty
 * steps. Tools permissions are needed (Read + Create) and Quick Start must be done.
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
        // Matches the Tools sidenav item's `tools` icon.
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
                    titleEmoji: '🛠️',
                    body: [
                        'Custom tools are Python functions you give your agents to call. They can read user input, call APIs and return data your flow uses downstream.',
                        "We'll build one together so you see where every piece lives.",
                    ],
                    width: 460,
                },
                buttons: {
                    next: 'Get started',
                    back: false,
                    skip: 'Skip',
                },
            },
            {
                id: 'open-tools',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.sidenavTools, side: 'right' },
                content: {
                    title: 'Open Tools',
                    body: [
                        'Click Tools in the navigation. Your tools live here — the custom ones you build, the built-in ones that ship with EpicStaff, and the MCP ones you connect.',
                    ],
                },
                fallbackContent: { title: 'Open Tools', body: ['Press Next to open Tools.'] },
                advance: {
                    kind: 'navigation',
                    url: TOOLS_DEFAULT_TAB_URL,
                    followNavigationsInto: TOOLS_URL,
                    onTargetClick: true,
                },
                // Next forces navigation to `/tools/custom` (target-click would route through `/tools`, which redirects
                // to the user's last visited tab — the step's exact-match advance would then not fire on `/tools/mcp`).
                buttons: { next: { label: 'Next', onPress: () => tourActions.openToolsCustomTab() }, back: 'Back' },
                showProgress: true,
            },
            {
                id: 'tools-list-create',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.createToolButton,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Create a tool',
                    body: ['Click Create tool to open the custom tool editor.'],
                },
                advance: { kind: 'anchor-appears', anchor: CREATE_TOOL_TOUR_ANCHORS.dialog },
                back: { toStep: 'open-tools' },
                buttons: { next: { label: 'Next', clicksTarget: true }, back: 'Back' },
                showProgress: true,
            },
            {
                id: 'name',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.nameField,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Name your tool',
                    body: [
                        'Give it a short, descriptive name. Agents see this name when they choose a tool to call, so make it tell them what the tool does.',
                    ],
                },
                // Back closes the dialog and steps to `tools-list-create`; the dialog-close effect would otherwise strand
                // the tour on a step whose target is gone.
                back: { toStep: 'tools-list-create', onPress: () => tourActions.closeCreateToolDialog() },
                buttons: {
                    next: { label: 'Next', enabledWhen: () => tourActions.hasName() },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'description',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.descriptionToggle, side: 'bottom' },
                content: {
                    title: 'Describe what the tool does',
                    body: [
                        'Open Description and write a sentence or two. The agent reads it to decide when to call the tool — a clear description means fewer wrong calls.',
                    ],
                },
                back: { toStep: 'name' },
                buttons: {
                    next: { label: 'Next', enabledWhen: () => tourActions.hasDescription() },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'user-input-section',
                // interactive: false so the + button inside the spotlight is click-blocked here — adding a row belongs
                // to the next step (`add-user-input`), and letting the user press + early leaves the tour stranded.
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.userInputSection, side: 'top', interactive: false },
                content: {
                    title: 'Inputs',
                    body: [
                        'Inputs are the values the tool needs to run. User Input is one of the kinds — the values set by whoever connects the tool to an agent.',
                    ],
                },
                // Skip the empty "add a row" step when the user already has one — e.g. after coming back from `row-name`
                // or replaying the tour with a pre-filled form.
                advance: {
                    kind: 'goto',
                    resolve: () => (tourActions.hasFirstUserInputRow() ? 'row-name' : 'add-user-input'),
                },
                back: { toStep: 'description' },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'add-user-input',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.userInputAddButton,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Add a User Input',
                    body: [
                        'The agent never sees it — use it for API keys, workspace ids and other per-connection settings.',
                        'Press + to add one.',
                    ],
                },
                // target-click (not anchor-appears on the new row): the add button's Angular (click)="addRow()" handler
                // runs the row insertion, and the same click event advances the tour — whether it comes from the user or
                // from Next's clicksTarget proxy.
                advance: { kind: 'target-click', timing: 'after-target' },
                back: { toStep: 'user-input-section' },
                buttons: { next: { label: 'Next', clicksTarget: true }, back: 'Back' },
                showProgress: true,
            },
            {
                id: 'row-name',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.userInputRowName,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Give the input a name',
                    body: [
                        'Name it the way the Python function will read it — this is the keyword argument your code receives.',
                    ],
                },
                // Adding a row cannot be cleanly undone from here; back goes to the step before the + press.
                back: { toStep: 'user-input-section' },
                buttons: {
                    next: { label: 'Next', enabledWhen: () => tourActions.firstUserInputRowNameIsValid() },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'row-type-open',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.userInputRowType, side: 'bottom' },
                content: {
                    title: 'Pick a type',
                    body: [
                        "Choose the input's type: string, number, boolean, array, or object. Object lets you nest fields inside — for a structured value like an address or a config block.",
                        [
                            { text: 'Open the picker to set it to ' },
                            { text: 'object', strong: true },
                            { text: ' and see how nesting works.' },
                        ],
                    ],
                },
                // `anchor-appears` fires when the dropdown panel renders (it carries the dropdown anchor), so clicking
                // the picker both opens it and advances the tour to the pick-object step. Next proxies the click so
                // pressing the tour's own button behaves exactly like clicking the type cell in the UI.
                advance: {
                    kind: 'anchor-appears',
                    anchor: CREATE_TOOL_TOUR_ANCHORS.userInputRowTypeDropdown,
                },
                back: { toStep: 'row-name' },
                buttons: { next: { label: 'Next', clicksTarget: true }, back: 'Back' },
                showProgress: true,
            },
            {
                id: 'row-type-pick-object',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.userInputRowTypeObject,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Pick object',
                    body: [
                        [
                            { text: 'Select ' },
                            { text: 'object', strong: true },
                            {
                                text: ' to see how nesting works. The other types stay greyed out for this walkthrough.',
                            },
                        ],
                    ],
                },
                // Fallback for when the dropdown closed before this step could attach (e.g. the user clicked outside):
                // the next step still needs object selected, so we point them back to the picker.
                fallbackContent: {
                    title: 'Reopen the picker',
                    body: ['Open the Type picker again and pick object.'],
                },
                advance: { kind: 'target-click', timing: 'after-target' },
                // Close the open type dropdown before stepping back; without this the picker stays up over the previous
                // step's popover. The facade routes this through the parameters-table-view, which owns the select cell.
                back: {
                    toStep: 'row-type-open',
                    onPress: () => tourActions.closeOpenTypeDropdown(),
                },
                buttons: { next: { label: 'Next', clicksTarget: true }, back: 'Back' },
                showProgress: true,
            },
            {
                id: 'define-fields',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.userInputRowFields,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Define the nested fields',
                    body: [
                        'An object input has its own fields. Click Define fields to open the inner table and add them, the same way you add top-level inputs.',
                    ],
                },
                advance: { kind: 'anchor-appears', anchor: CREATE_TOOL_TOUR_ANCHORS.breadcrumbHome },
                // Skip the pick-object step on Back: by this point the type is already set to object, so pointing the
                // user at the (now closed) dropdown and asking them to reopen it would be busywork. Back instead lands
                // on `row-type-open`, which highlights the type cell as-is.
                back: { toStep: 'row-type-open' },
                buttons: { next: { label: 'Next', clicksTarget: true }, back: 'Back' },
                showProgress: true,
            },
            {
                id: 'add-child-user-input',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.childUserInputAddButton,
                    side: 'left',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Add a nested field',
                    body: [
                        'Nested fields work the same as top-level inputs: give each one a name and a type. Press + to add a string field inside your object.',
                    ],
                },
                // anchor-appears (not target-click) so that on re-entry — Back-and-redrill — a child row already there
                // skips this step automatically (requireTransition is false by default: the engine treats an already-
                // present anchor as "condition met" and advances immediately). The + click still advances the first
                // time, because adding the row renders the first child's name cell with the anchor.
                advance: { kind: 'anchor-appears', anchor: CREATE_TOOL_TOUR_ANCHORS.childUserInputRowName },
                // Back un-drills (clicks the home crumb) and lands on `define-fields`. There is no sensible step to go
                // back to inside the drill from here, and `define-fields` is where the user came from.
                back: { toStep: 'define-fields', onPress: () => tourActions.backToTopLevel() },
                buttons: { next: { label: 'Next', clicksTarget: true }, back: 'Back' },
                showProgress: true,
            },
            {
                id: 'child-row-name',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.childUserInputRowName,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Name the nested field',
                    body: [
                        'Same rule as before — name it the way the Python code will read it. For an object input, your function receives a dict and reads this field by name.',
                    ],
                },
                // Going back one drilled step would land on `add-child-user-input`, which would then auto-advance back
                // here (its anchor is now present). Un-drill instead — the user can re-enter and this step will show
                // again because `add-child-user-input` skips on a pre-existing row.
                back: { toStep: 'define-fields', onPress: () => tourActions.backToTopLevel() },
                buttons: {
                    next: { label: 'Next', enabledWhen: () => tourActions.firstChildUserInputRowNameIsValid() },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'child-row-value',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.childUserInputRowDefaultValue,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Give it a value',
                    body: [
                        "Type a value here. It's what the tool receives when the connection leaves this field empty, so the agent always has something to work with.",
                    ],
                },
                back: { toStep: 'child-row-name' },
                buttons: {
                    next: {
                        label: 'Next',
                        enabledWhen: () => tourActions.firstChildUserInputRowDefaultValueHasValue(),
                    },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'breadcrumbs-overview',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.breadcrumbNav,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                    interactive: false,
                },
                content: {
                    title: 'Where you are',
                    body: [
                        'This breadcrumb shows which level you are editing. Each crumb is a level — click any of them to jump back up.',
                    ],
                },
                back: { toStep: 'child-row-value' },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'drill-home',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.breadcrumbHome,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Back to the top level',
                    body: [
                        'You can nest object fields as deep as you need. Click the home icon in the breadcrumb to come back up.',
                    ],
                },
                advance: { kind: 'target-click', timing: 'after-target' },
                back: { toStep: 'breadcrumbs-overview' },
                buttons: { next: { label: 'Next', clicksTarget: true }, back: 'Back' },
                showProgress: true,
            },
            {
                id: 'row-description',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.userInputRowDesc,
                    side: 'bottom',
                    waitMs: TARGET_WAIT_MS,
                },
                content: {
                    title: 'Describe the input',
                    body: [
                        'Write what the input is for. The person who connects the tool reads this when they fill it in.',
                    ],
                },
                back: { toStep: 'define-fields' },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'row-required',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.userInputRowRequired, side: 'bottom' },
                content: {
                    title: 'Mark it required',
                    body: [
                        'A required User Input with no default must be filled in every time the tool is connected to an agent. Leave it off and the connection can skip it.',
                    ],
                },
                // Required is the rightmost column; on narrow dialogs it sits past the wrapper's visible area. Scroll
                // the table's own horizontal container all the way right so the spotlight has room to open below the
                // checkbox without the popover eclipsing it.
                onEnter: () => scrollUserInputTableToRight(),
                back: { toStep: 'row-description' },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'agent-input-section',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.agentInputSection,
                    side: 'top',
                    interactive: false,
                },
                content: {
                    title: 'Agent Input',
                    body: [
                        "Agent Input is the opposite of User Input — the agent fills it in each time it calls the tool. Think of it as the tool's call arguments.",
                        'Use it for values the agent decides at runtime, like a search query or the id of a record it just read.',
                    ],
                },
                back: { toStep: 'row-required' },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'mixed-section',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.mixedSection,
                    side: 'top',
                    interactive: false,
                },
                content: {
                    title: 'Mixed Input',
                    body: [
                        'Mixed is the middle ground — pre-fill it on the connection like User Input, and if you leave it empty the agent fills it at call time instead.',
                        'Use it for values that have a sensible default per connection but can be overridden on a specific call.',
                    ],
                },
                back: { toStep: 'agent-input-section' },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'table-toggle',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.tableToggle, side: 'bottom' },
                content: {
                    title: 'Switch off Table mode',
                    body: [
                        'Table mode is one way to define inputs. Flip the toggle off to switch to raw JSON — useful when you want to paste a schema or edit it as text. Click the toggle to see it.',
                    ],
                },
                // advance fires when the JSON editor appears — the user may toggle it off themselves, or press Next
                // which flips the mode through the facade. The anchor sits on the wrapper `<div>`, not the checkbox,
                // so clicksTarget cannot reach the toggle; `onPress` calls the setter directly instead.
                advance: { kind: 'anchor-appears', anchor: CREATE_TOOL_TOUR_ANCHORS.jsonEditor },
                back: { toStep: 'mixed-section' },
                buttons: {
                    next: { label: 'Next', onPress: () => tourActions.setParametersTableMode(false) },
                    back: 'Back',
                },
                showProgress: true,
            },
            {
                id: 'json-editor',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.jsonEditor,
                    side: 'right',
                    waitMs: TARGET_WAIT_MS,
                    interactive: false,
                },
                content: {
                    title: 'Inputs as JSON',
                    body: [
                        'This is the same inputs as JSON Schema. Edit either view — the other one reflects your changes.',
                    ],
                },
                // Back flips Table mode back on so the user lands on the previous step with the table visible — without
                // this they would see the JSON editor still open while the spotlight pointed at the toggle.
                back: {
                    toStep: 'table-toggle',
                    onPress: () => tourActions.setParametersTableMode(true),
                },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'python-editor',
                target: {
                    anchor: CREATE_TOOL_TOUR_ANCHORS.pythonEditor,
                    side: 'left',
                    interactive: false,
                },
                content: {
                    title: 'The Python that runs',
                    body: [
                        "Write the function the agent calls. It receives the inputs you declared above as keyword arguments and returns a value the agent sees as the tool's result.",
                    ],
                },
                back: { toStep: 'json-editor' },
                buttons: { next: 'Next', back: 'Back' },
                showProgress: true,
            },
            {
                id: 'save',
                target: { anchor: CREATE_TOOL_TOUR_ANCHORS.saveButton, side: 'bottom' },
                content: {
                    title: 'Save your tool',
                    body: [
                        'Press Save to store the tool. You can edit it any time from this list — and reach it from an agent via the Tools panel.',
                    ],
                },
                // target-click so either the user clicking Save themselves or Finish proxying the click ends the tour
                // (this is the last step). The button's (click) handler runs submit() — saving the tool and closing
                // the dialog on success, consistent with the user confirming their creation.
                advance: { kind: 'target-click', timing: 'after-target' },
                back: { toStep: 'python-editor' },
                buttons: { next: { label: 'Finish', clicksTarget: true }, back: 'Back' },
                showProgress: true,
            },
        ],
    };
}
