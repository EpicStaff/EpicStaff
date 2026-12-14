import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { tourAnchorSelector } from '../../core/guided-tour';
import { TourIntent, TourStepView } from '../../core/guided-tour/renderer/tour-renderer';
import { GuidedTourTestbed, setUpGuidedTourTestbed } from '../../core/guided-tour/testing/guided-tour-testing';
import { PermissionsService } from '../../services/auth/permissions.service';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CREATE_FLOW_TOUR_KEY, createCreateFlowTour } from './create-flow-tour.definition';
import { CreateFlowTourActions } from './create-flow-tour-actions.service';
import { CREATE_FLOW_TOUR_ANCHORS } from './create-flow-tour-anchors';

// Production routes redirect /flows to the last visited tab, defaulting to /flows/my. The stub route table below
// mirrors that so the `navigation` advance (which matches the exact URL) completes on the landing tab.
const FLOWS_URL = '/flows';
const FLOWS_LANDING_URL = '/flows/my';
const FLOW_EDITOR_URL = '/flows/42';

describe('Create Flow tour definition', () => {
    let testbed: GuidedTourTestbed;
    let router: Router;
    /** What the signed-in user may do with flows; no other resource is granted. */
    let flowActions: WritableSignal<readonly ActionCode[]>;

    beforeEach(() => {
        flowActions = signal([ActionCode.Read, ActionCode.Create, ActionCode.Update]);
        testbed = setUpGuidedTourTestbed({
            tours: [createCreateFlowTour],
            routes: [
                { path: 'flows', redirectTo: 'flows/my', pathMatch: 'full' },
                { path: 'flows/my', children: [] },
                { path: '**', children: [] },
            ],
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Flows && flowActions().includes(action),
                    },
                },
            ],
        });
        // The Flow tour is gated on Quick Start being complete: pre-complete it so permission tests see the tour.
        testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
        router = TestBed.inject(Router);
    });

    afterEach(() => testbed.cleanUp());

    function view(): TourStepView {
        const shown = testbed.renderer().view;
        if (!shown) {
            throw new Error('No step is shown.');
        }
        return shown;
    }

    /** The step's text as read, formatting dropped. */
    function bodyText(): string {
        return view()
            .content.body.map((paragraph) =>
                typeof paragraph === 'string' ? paragraph : paragraph.map((run) => run.text).join('')
            )
            .join(' ');
    }

    function press(...intents: TourIntent[]): void {
        intents.forEach((intent) => testbed.renderer().press(intent));
    }

    function clickAnchor(anchor: string): void {
        document.querySelector<HTMLElement>(tourAnchorSelector(anchor))?.click();
    }

    async function routerSettled(): Promise<void> {
        await vi.waitFor(() => expect(router.currentNavigation()).toBeNull());
    }

    /** Lets a MutationObserver see a DOM change. */
    async function domObserved(): Promise<void> {
        await Promise.resolve();
        await Promise.resolve();
    }

    it('is registered under create-flow and labelled "Create Flow" with the flows icon', async () => {
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        const tour = testbed.service.activeTour();

        expect(tour?.key).toBe('create-flow');
        expect(tour?.label).toBe('Create Flow');
        expect(tour?.icon).toBe('flows');
        expect(tour?.autoStart).toBe('manual');
    });

    it('defines twenty-four steps in order, with the canvas-interaction block (including the four field sub-steps) between flow-settings and save', async () => {
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);

        expect(testbed.service.activeTour()?.steps.map((step) => step.id)).toEqual([
            'welcome',
            'open-flows',
            'create-flow',
            'create-flow-dialog',
            'editor-welcome',
            'domain',
            'flow-settings',
            'open-node-palette',
            'explore-node-palette',
            'pick-python-node',
            'open-node-settings',
            'node-settings-fields',
            'node-settings-name',
            'node-settings-input-list',
            'node-settings-output-path',
            'node-settings-code',
            'close-node-panel',
            'connect-nodes',
            'save',
            'save-status',
            'run',
            'sessions',
            'back-to-list',
            'done',
        ]);
    });

    it('counts the twenty-two progress-showing steps — welcome and done are not counted', async () => {
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        const steps = testbed.service.activeTour()?.steps ?? [];

        const uncounted = steps.filter((step) => !step.showProgress).map((step) => step.id);
        expect(uncounted).toEqual(['welcome', 'done']);
        expect(steps.filter((step) => step.showProgress).length).toBe(22);
    });

    it.each<[stepId: string, title: string, anchor: string]>([
        ['domain', 'Set up your inputs', CREATE_FLOW_TOUR_ANCHORS.domainButton],
        ['flow-settings', 'Flow settings', CREATE_FLOW_TOUR_ANCHORS.flowSettingsButton],
        ['save', 'Save and version your flow', CREATE_FLOW_TOUR_ANCHORS.saveButton],
        ['save-status', 'Save status', CREATE_FLOW_TOUR_ANCHORS.saveStatus],
        ['sessions', 'Sessions', CREATE_FLOW_TOUR_ANCHORS.sessionsButton],
    ])('wires the %s step to its header anchor with title "%s"', async (stepId, title, anchor) => {
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        const step = testbed.service.activeTour()?.steps.find((s) => s.id === stepId);
        const content =
            typeof step?.content === 'function' ? step.content({ targetAttribute: () => null }) : step?.content;

        expect(content?.title).toBe(title);
        expect(step?.target?.anchor).toBe(anchor);
    });

    it.each<[user: string, actions: ActionCode[], isAvailable: boolean]>([
        ['reads, creates and edits flows', [ActionCode.Read, ActionCode.Create, ActionCode.Update], true],
        ['cannot edit flows', [ActionCode.Read, ActionCode.Create], false],
        ['cannot create flows', [ActionCode.Read, ActionCode.Update], false],
        ['cannot read flows', [ActionCode.Create, ActionCode.Update], false],
        ['only reads flows', [ActionCode.Read], false],
        ['has no permission on flows', [], false],
    ])('is offered only to a user who reads, creates and edits flows: one who %s', (_user, actions, isAvailable) => {
        flowActions.set(actions);

        expect(testbed.service.replayableTours().some((tour) => tour.key === 'create-flow')).toBe(isAvailable);
    });

    it('is hidden until Quick Start has been completed', () => {
        // Sign a user back in without any completed tours: the Flow tour must not show in the Help menu.
        testbed.progressStore.signIn(1, []);

        expect(testbed.service.replayableTours().some((tour) => tour.key === 'create-flow')).toBe(false);
    });

    it('appears once Quick Start is complete', () => {
        testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);

        expect(testbed.service.replayableTours().some((tour) => tour.key === 'create-flow')).toBe(true);
    });

    it('never starts by itself, only from the Help menu', async () => {
        testbed.connectAppShell();

        testbed.progressStore.signIn(1);
        await testbed.settle();

        expect(testbed.service.activeTour()).toBeNull();
    });

    it('welcomes with Get started and Skip in the bottom-start corner; Skip saves it as completed', async () => {
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);

        expect(view().content.title).toBe('Create your first flow');
        expect(view().target).toBeNull();
        expect(view().floating).toBe('bottom-start');
        expect(view().buttons).toEqual({
            next: 'Get started',
            nextProxiesTarget: false,
            nextDisabled: false,
            back: false,
            skip: 'Skip',
            skipTo: false,
            skipToPrimary: false,
            close: true,
        });
        expect(view().progress).toBeNull();

        press('skip');

        expect(testbed.progressStore.savedTourKeys).toEqual(['create-flow']);
    });

    describe('Open Flows', () => {
        it('points at the Flows item as step 1 of 18; clicking it opens the Flows page, then points at Create flow', async () => {
            const flowsItem = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
            await router.navigateByUrl('/agents');
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            press('next');

            expect(view().target).toBe(flowsItem);
            expect(view().side).toBe('right');
            expect(view().progress).toEqual({ current: 1, total: 22 });
            expect(bodyText()).toContain('Click Flows in the navigation');

            flowsItem.click();
            await routerSettled();
            // The page is loaded lazily: its header renders after the navigation.
            const createFlowButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
            await domObserved();

            expect(router.url).toBe(FLOWS_LANDING_URL);
            expect(view().content.title).toBe('Create a flow');
            expect(view().target).toBe(createFlowButton);
        });

        it('with the Flows item hidden (phone drawer, an app), floats with copy that works without it; Next opens Flows', async () => {
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows, { hidden: true });
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
            await router.navigateByUrl('/agents');
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            press('next');

            expect(bodyText()).toContain('Press Next to open Flows');

            press('next');
            await routerSettled();

            expect(router.url).toBe(FLOWS_LANDING_URL);
            expect(view().content.title).toBe('Create a flow');
        });
    });

    it('points at Create flow with a target-proxy Next; advances when the create-flow dialog opens', async () => {
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
        const createFlowButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        await router.navigateByUrl(FLOWS_URL);
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        press('next', 'next');

        expect(view().content.title).toBe('Create a flow');
        expect(view().target).toBe(createFlowButton);
        // Next is shown and clicks the real Create flow button rather than advancing directly.
        expect(view().buttons.next).toBe('Next');
        expect(view().buttons.nextProxiesTarget).toBe(true);
        expect(view().progress).toEqual({ current: 2, total: 22 });

        createFlowButton.click();
        // The real signal to advance is the dialog's anchor appearing — not the editor's Run button.
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlowDialog);
        await domObserved();

        expect(view().content.title).toBe('Name your flow');
    });

    it('stays on "Create a flow" if the user cancels the dialog — the create-flow-dialog anchor never appears', async () => {
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
        const createFlowButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        await router.navigateByUrl(FLOWS_URL);
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        press('next', 'next');
        expect(view().content.title).toBe('Create a flow');

        // User clicks Create flow, then Cancel in the dialog: the dialog host never mounts, so the anchor never appears.
        createFlowButton.click();
        await domObserved();

        expect(view().content.title).toBe('Create a flow');
    });

    it('walks the editor with Next: welcome, dialog, editor welcome, domain, settings, the six canvas steps, save, save-status, run, sessions, back to list; Finish saves it', async () => {
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.backToList);
        await router.navigateByUrl(FLOWS_URL);
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        press('next', 'next');

        clickAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        // The dialog host opens first — its anchor appearing drives the advance to `create-flow-dialog`.
        const createFlowDialog = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlowDialog);
        await domObserved();

        expect(view().content.title).toBe('Name your flow');
        expect(view().target).toBe(createFlowDialog);
        expect(view().progress).toEqual({ current: 3, total: 22 });

        // The dialog's success path advances the tour from the facade — Next alone cannot, because the step pins
        // itself through goto-to-self until the backend confirms the creation.
        const tourActions = TestBed.inject(CreateFlowTourActions);
        await router.navigateByUrl(FLOW_EDITOR_URL);
        const canvas = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.canvas);
        const domainButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.domainButton);
        const flowSettingsButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.flowSettingsButton);
        const saveButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.saveButton);
        const saveStatus = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.saveStatus);
        const runButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.runButton);
        const sessionsButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sessionsButton);
        tourActions.notifyCreateFlowSubmitting();
        await domObserved();

        expect(view().content.title).toBe('This is the flow editor');
        expect(view().target).toBeNull();
        expect(view().buttons.back).toBe(false);
        expect(view().progress).toEqual({ current: 4, total: 22 });

        press('next');
        expect(view().content.title).toBe('Set up your inputs');
        expect(view().target).toBe(domainButton);
        expect(view().progress).toEqual({ current: 5, total: 22 });

        press('next');
        expect(view().content.title).toBe('Flow settings');
        expect(view().target).toBe(flowSettingsButton);
        expect(view().progress).toEqual({ current: 6, total: 22 });

        press('next');
        expect(view().content.title).toBe('Add your first node');
        expect(view().target).toBe(canvas);
        expect(view().progress).toEqual({ current: 7, total: 22 });

        // Right-click opens the context menu: its anchor transitions from absent to present and advances the step.
        const contextMenu = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.contextMenu);
        const pythonMenuItem = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.pythonNodeMenuItem, {
            parent: contextMenu,
        });
        await domObserved();

        expect(view().content.title).toBe('The node palette');
        expect(view().target).toBe(contextMenu);
        expect(view().progress).toEqual({ current: 8, total: 22 });

        press('next');
        expect(view().content.title).toBe('Pick a Python node');
        expect(view().target).toBe(pythonMenuItem);
        expect(view().progress).toEqual({ current: 9, total: 22 });

        // Picking Python drops a Python node on the canvas.
        const pythonNode = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.pythonNodeOnCanvas);
        await domObserved();

        expect(view().content.title).toBe('Open its settings');
        expect(view().target).toBe(pythonNode);
        expect(view().progress).toEqual({ current: 10, total: 22 });

        // Clicking the Python node opens the settings panel.
        const nodeSettingsPanel = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsPanel);
        const nodeSettingsClose = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsClose, {
            parent: nodeSettingsPanel,
        });
        await domObserved();

        expect(view().content.title).toBe('Configure the node');
        expect(view().target).toBe(nodeSettingsPanel);
        expect(view().progress).toEqual({ current: 11, total: 22 });

        // The four field walkthrough sub-steps live between the overview and Close the panel.
        const nameField = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsName, {
            parent: nodeSettingsPanel,
        });
        const inputListField = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsInputList, {
            parent: nodeSettingsPanel,
        });
        const outputPathField = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsOutputPath, {
            parent: nodeSettingsPanel,
        });
        const codeEditorField = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsCodeEditor, {
            parent: nodeSettingsPanel,
        });

        press('next');
        expect(view().content.title).toBe('Name the node');
        expect(view().target).toBe(nameField);
        expect(view().progress).toEqual({ current: 12, total: 22 });

        press('next');
        expect(view().content.title).toBe('Input list');
        expect(view().target).toBe(inputListField);
        expect(view().progress).toEqual({ current: 13, total: 22 });

        press('next');
        expect(view().content.title).toBe('Output variable path');
        expect(view().target).toBe(outputPathField);
        expect(view().progress).toEqual({ current: 14, total: 22 });

        press('next');
        expect(view().content.title).toBe('The Python editor');
        expect(view().target).toBe(codeEditorField);
        expect(view().progress).toEqual({ current: 15, total: 22 });

        press('next');
        expect(view().content.title).toBe('Close the panel');
        expect(view().target).toBe(nodeSettingsClose);
        expect(view().progress).toEqual({ current: 16, total: 22 });

        // Clicking the X advances the step via target-click after-target.
        nodeSettingsClose.click();
        await domObserved();

        expect(view().content.title).toBe('Connect Start to your node');
        expect(view().target).toBe(canvas);
        expect(view().buttons.next).toBe(false);
        expect(view().progress).toEqual({ current: 17, total: 22 });

        // Draw the Start → Python connection: the facade effect on hasConnectionStartToLatestPython calls tour.next().
        const hasConnection = signal(false);
        const releaseEditor = tourActions.registerFlowEditor({ hasConnectionStartToLatestPython: hasConnection });
        hasConnection.set(true);
        TestBed.tick();
        await domObserved();

        expect(view().content.title).toBe('Save and version your flow');
        expect(view().target).toBe(saveButton);
        expect(view().progress).toEqual({ current: 18, total: 22 });

        press('next');
        expect(view().content.title).toBe('Save status');
        expect(view().target).toBe(saveStatus);
        expect(view().progress).toEqual({ current: 19, total: 22 });

        press('next');
        expect(view().content.title).toBe('Run your flow');
        expect(view().target).toBe(runButton);
        expect(view().progress).toEqual({ current: 20, total: 22 });

        press('next');
        expect(view().content.title).toBe('Sessions');
        expect(view().target).toBe(sessionsButton);
        expect(view().progress).toEqual({ current: 21, total: 22 });

        press('next');
        expect(view().content.title).toBe('Back to your flows');
        expect(view().target).toBe(document.querySelector(tourAnchorSelector(CREATE_FLOW_TOUR_ANCHORS.backToList)));
        expect(view().progress).toEqual({ current: 22, total: 22 });

        press('next');
        expect(view().content.title).toBe("You're ready to build");
        expect(view().target).toBeNull();
        expect(view().buttons).toEqual({
            next: 'Finish',
            nextProxiesTarget: false,
            nextDisabled: false,
            back: false,
            skip: false,
            skipTo: false,
            skipToPrimary: false,
            close: true,
        });

        press('next');

        expect(testbed.renderer().isDisposed).toBe(true);
        expect(testbed.progressStore.savedTourKeys).toEqual(['create-flow']);
        releaseEditor();
    });

    it('stays open on "Create a flow" even if the user wanders off — routeScope is intentionally not set because the Flows landing redirects (/flows → /flows/my) and the route matcher is exact; Skip still ends it', async () => {
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        await router.navigateByUrl(FLOWS_URL);
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        press('next', 'next');
        expect(view().content.title).toBe('Create a flow');

        await router.navigateByUrl('/agents');

        expect(testbed.renderer().isDisposed).toBe(false);

        press('skip');

        expect(testbed.renderer().isDisposed).toBe(true);
        expect(testbed.progressStore.savedTourKeys).toEqual(['create-flow']);
    });

    describe('create-flow-dialog step', () => {
        /** Returns the step definition by id (what the engine was handed, not what the renderer shows). */
        async function step(id: string): Promise<ReturnType<typeof getStep>> {
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            const found = getStep(id);
            if (!found) throw new Error(`No step with id ${id}`);
            return found;
        }

        function getStep(id: string) {
            return testbed.service.activeTour()?.steps.find((s) => s.id === id);
        }

        it('pins itself on Next via goto-to-self; Next gates on flowNameIsValid and submits via the facade', async () => {
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const submit = vi.spyOn(tourActions, 'submitCreateFlowDialog').mockImplementation(() => undefined);
            // Name starts empty — flowNameIsValid is false until a registered Signal says otherwise.
            const nameValue = signal('');
            tourActions.registerFlowNameValue(nameValue);

            const dialogStep = await step('create-flow-dialog');
            expect(dialogStep?.advance).toEqual({ kind: 'goto', resolve: expect.any(Function) });
            // `goto` returns the step's own id — the engine keeps the step until the facade calls tour.next().
            expect(dialogStep?.advance && 'resolve' in dialogStep.advance ? dialogStep.advance.resolve() : null).toBe(
                'create-flow-dialog'
            );

            // Next button definition uses enabledWhen + onPress
            const next = dialogStep?.buttons?.next;
            expect(typeof next === 'object' && next ? next.label : null).toBe('Next');
            expect(typeof next === 'object' && next && 'enabledWhen' in next ? next.enabledWhen?.() : null).toBe(false);

            nameValue.set('My flow');
            expect(typeof next === 'object' && next && 'enabledWhen' in next ? next.enabledWhen?.() : null).toBe(true);

            // onPress submits the dialog through the facade.
            if (typeof next === 'object' && next && 'onPress' in next) next.onPress?.();
            expect(submit).toHaveBeenCalledTimes(1);
        });

        it('Back goes to the create-flow step and closes the dialog through the facade', async () => {
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const close = vi.spyOn(tourActions, 'closeCreateFlowDialog').mockImplementation(() => undefined);
            const dialogStep = await step('create-flow-dialog');

            expect(dialogStep?.back?.toStep).toBe('create-flow');
            dialogStep?.back?.onPress?.();
            expect(close).toHaveBeenCalledTimes(1);
        });
    });

    describe('canvas-interaction steps', () => {
        function getStep(id: string) {
            return testbed.service.activeTour()?.steps.find((s) => s.id === id);
        }

        it('open-node-palette: targets the canvas, hides Next, advances when the context menu anchor appears (requireTransition); onEnter/onLeave lock the editor chrome', async () => {
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const chromeLock = vi.spyOn(tourActions, 'setEditorChromeLocked').mockImplementation(() => undefined);
            const step = getStep('open-node-palette');

            expect(step?.target?.anchor).toBe(CREATE_FLOW_TOUR_ANCHORS.canvas);
            expect(step?.showProgress).toBe(true);
            expect(step?.buttons?.next).toBe(false);
            expect(step?.advance).toEqual({
                kind: 'anchor-appears',
                anchor: CREATE_FLOW_TOUR_ANCHORS.contextMenu,
                requireTransition: true,
            });

            step?.onEnter?.();
            expect(chromeLock).toHaveBeenLastCalledWith(true);
            step?.onLeave?.();
            expect(chromeLock).toHaveBeenLastCalledWith(false);
        });

        it('explore-node-palette: targets the context menu on the right with default Next; onEnter/onLeave lock the palette; Back closes the menu and goes to open-node-palette', async () => {
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const closeMenu = vi.spyOn(tourActions, 'closeContextMenu').mockImplementation(() => undefined);
            const lock = vi.spyOn(tourActions, 'setPaletteSelectionLocked').mockImplementation(() => undefined);
            const step = getStep('explore-node-palette');

            expect(step?.id).toBe('explore-node-palette');
            expect(step?.target?.anchor).toBe(CREATE_FLOW_TOUR_ANCHORS.contextMenu);
            expect(step?.target?.side).toBe('right');
            // No explicit advance kind → engine defaults to Next-only.
            expect(step?.advance).toBeUndefined();
            expect(step?.back?.toStep).toBe('open-node-palette');

            // The palette is read-only on this step — a click inside would pick a node and skip `pick-python-node`.
            // The block is driven by onEnter/onLeave on the step (not by the engine's `interactive: false`, which
            // did not reliably catch clicks inside the CDK overlay pane).
            step?.onEnter?.();
            expect(lock).toHaveBeenLastCalledWith(true);
            step?.onLeave?.();
            expect(lock).toHaveBeenLastCalledWith(false);

            step?.back?.onPress?.();
            expect(closeMenu).toHaveBeenCalledTimes(1);
        });

        it('pick-python-node: targets the Python menu item, advances when a Python node appears; Back goes to explore-node-palette with no side effect', async () => {
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const closeMenu = vi.spyOn(tourActions, 'closeContextMenu').mockImplementation(() => undefined);
            const step = getStep('pick-python-node');

            expect(step?.target?.anchor).toBe(CREATE_FLOW_TOUR_ANCHORS.pythonNodeMenuItem);
            expect(step?.advance).toEqual({
                kind: 'anchor-appears',
                anchor: CREATE_FLOW_TOUR_ANCHORS.pythonNodeOnCanvas,
                requireTransition: true,
            });
            // Next is hidden — the only valid move is a click on Python in the palette.
            expect(step?.buttons?.next).toBe(false);
            expect(step?.back?.toStep).toBe('explore-node-palette');
            // The closeContextMenu side effect moved to explore-node-palette's Back.
            expect(step?.back?.onPress).toBeUndefined();

            step?.back?.onPress?.();
            expect(closeMenu).not.toHaveBeenCalled();
        });

        it('open-node-settings: targets the Python node, advances when the settings panel appears; onEnter/onLeave lock node deletion; Back removes the node and reopens the menu', async () => {
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const removeNode = vi.spyOn(tourActions, 'removeLatestPythonNode').mockImplementation(() => undefined);
            const openMenu = vi.spyOn(tourActions, 'openContextMenuAtDefaultPosition').mockImplementation(() => {});
            const deletionLock = vi.spyOn(tourActions, 'setNodeDeletionLocked').mockImplementation(() => undefined);
            const step = getStep('open-node-settings');

            expect(step?.target?.anchor).toBe(CREATE_FLOW_TOUR_ANCHORS.pythonNodeOnCanvas);
            expect(step?.advance).toEqual({
                kind: 'anchor-appears',
                anchor: CREATE_FLOW_TOUR_ANCHORS.nodeSettingsPanel,
                requireTransition: true,
            });
            // Next is hidden — the only valid move is a click on the node that opens the settings panel.
            expect(step?.buttons?.next).toBe(false);
            expect(step?.back?.toStep).toBe('pick-python-node');

            step?.onEnter?.();
            expect(deletionLock).toHaveBeenLastCalledWith(true);
            step?.onLeave?.();
            expect(deletionLock).toHaveBeenLastCalledWith(false);

            step?.back?.onPress?.();
            expect(removeNode).toHaveBeenCalledTimes(1);
            expect(openMenu).toHaveBeenCalledTimes(1);
        });

        it('node-settings-fields: targets the settings panel with default Next advance; onEnter/onLeave lock the panel and node deletion; Back closes it', async () => {
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const closePanel = vi.spyOn(tourActions, 'closeNodeSettingsPanel').mockImplementation(() => undefined);
            const panelLock = vi.spyOn(tourActions, 'setPanelSelectionLocked').mockImplementation(() => undefined);
            const deletionLock = vi.spyOn(tourActions, 'setNodeDeletionLocked').mockImplementation(() => undefined);
            const step = getStep('node-settings-fields');

            expect(step?.target?.anchor).toBe(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsPanel);
            // No explicit advance → engine defaults to Next-only.
            expect(step?.advance).toBeUndefined();
            expect(step?.back?.toStep).toBe('open-node-settings');

            // The panel is read-only across the walkthrough — a click inside would edit a field or close the panel
            // and desync the sub-steps that follow. Deletion is locked for the same reason.
            step?.onEnter?.();
            expect(panelLock).toHaveBeenLastCalledWith(true);
            expect(deletionLock).toHaveBeenLastCalledWith(true);
            step?.onLeave?.();
            expect(panelLock).toHaveBeenLastCalledWith(false);
            expect(deletionLock).toHaveBeenLastCalledWith(false);

            step?.back?.onPress?.();
            expect(closePanel).toHaveBeenCalledTimes(1);
        });

        it.each<[stepId: string, title: string, anchor: string, backTo: string]>([
            ['node-settings-name', 'Name the node', CREATE_FLOW_TOUR_ANCHORS.nodeSettingsName, 'node-settings-fields'],
            [
                'node-settings-input-list',
                'Input list',
                CREATE_FLOW_TOUR_ANCHORS.nodeSettingsInputList,
                'node-settings-name',
            ],
            [
                'node-settings-output-path',
                'Output variable path',
                CREATE_FLOW_TOUR_ANCHORS.nodeSettingsOutputPath,
                'node-settings-input-list',
            ],
            [
                'node-settings-code',
                'The Python editor',
                CREATE_FLOW_TOUR_ANCHORS.nodeSettingsCodeEditor,
                'node-settings-output-path',
            ],
        ])(
            '%s field sub-step: targets its field on the left, locks the panel and node deletion via onEnter/onLeave, Back goes to %s',
            async (stepId, title, anchor, backTo) => {
                await testbed.service.start(CREATE_FLOW_TOUR_KEY);
                const tourActions = TestBed.inject(CreateFlowTourActions);
                const panelLock = vi.spyOn(tourActions, 'setPanelSelectionLocked').mockImplementation(() => undefined);
                const deletionLock = vi.spyOn(tourActions, 'setNodeDeletionLocked').mockImplementation(() => undefined);
                const step = getStep(stepId);

                expect(step?.target?.anchor).toBe(anchor);
                expect(step?.target?.side).toBe('left');
                const content =
                    typeof step?.content === 'function' ? step.content({ targetAttribute: () => null }) : step?.content;
                expect(content?.title).toBe(title);
                expect(step?.back?.toStep).toBe(backTo);
                // These sub-steps have no side effect on Back — just a toStep.
                expect(step?.back?.onPress).toBeUndefined();
                // No explicit advance → Next moves on.
                expect(step?.advance).toBeUndefined();

                step?.onEnter?.();
                expect(panelLock).toHaveBeenLastCalledWith(true);
                expect(deletionLock).toHaveBeenLastCalledWith(true);
                step?.onLeave?.();
                expect(panelLock).toHaveBeenLastCalledWith(false);
                expect(deletionLock).toHaveBeenLastCalledWith(false);
            }
        );

        it('close-node-panel: targets the X button, advances on target-click after-target, Next proxies the X; onEnter/onLeave lock node deletion; Back returns to the code editor sub-step with no side effect', async () => {
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const deletionLock = vi.spyOn(tourActions, 'setNodeDeletionLocked').mockImplementation(() => undefined);
            const step = getStep('close-node-panel');

            expect(step?.target?.anchor).toBe(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsClose);
            expect(step?.advance).toEqual({ kind: 'target-click', timing: 'after-target' });
            // Without `clicksTarget`, Next would show but do nothing — target-click only responds to a real click on the X.
            const next = step?.buttons?.next;
            expect(typeof next === 'object' && next ? next.label : null).toBe('Next');
            expect(typeof next === 'object' && next && 'clicksTarget' in next ? next.clicksTarget : null).toBe(true);
            // The panel is still open on this step, so Back just rewinds to the last walkthrough sub-step.
            expect(step?.back?.toStep).toBe('node-settings-code');
            expect(step?.back?.onPress).toBeUndefined();

            step?.onEnter?.();
            expect(deletionLock).toHaveBeenLastCalledWith(true);
            step?.onLeave?.();
            expect(deletionLock).toHaveBeenLastCalledWith(false);
        });

        it('connect-nodes: targets the canvas, hides Next, pins itself via goto-to-self; onEnter/onLeave lock node deletion and the editor chrome; Back reopens the settings panel', async () => {
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            const tourActions = TestBed.inject(CreateFlowTourActions);
            const openPanel = vi.spyOn(tourActions, 'openLatestPythonNodePanel').mockImplementation(() => undefined);
            const deletionLock = vi.spyOn(tourActions, 'setNodeDeletionLocked').mockImplementation(() => undefined);
            const chromeLock = vi.spyOn(tourActions, 'setEditorChromeLocked').mockImplementation(() => undefined);
            const step = getStep('connect-nodes');

            expect(step?.target?.anchor).toBe(CREATE_FLOW_TOUR_ANCHORS.canvas);
            expect(step?.buttons?.next).toBe(false);
            expect(step?.advance).toEqual({ kind: 'goto', resolve: expect.any(Function) });
            expect(step?.advance && 'resolve' in step.advance ? step.advance.resolve() : null).toBe('connect-nodes');
            expect(step?.back?.toStep).toBe('close-node-panel');

            step?.onEnter?.();
            expect(deletionLock).toHaveBeenLastCalledWith(true);
            expect(chromeLock).toHaveBeenLastCalledWith(true);
            step?.onLeave?.();
            expect(deletionLock).toHaveBeenLastCalledWith(false);
            expect(chromeLock).toHaveBeenLastCalledWith(false);

            step?.back?.onPress?.();
            expect(openPanel).toHaveBeenCalledTimes(1);
        });

        it('auto-advances connect-nodes the moment hasConnectionStartToLatestPython turns true', async () => {
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
            await router.navigateByUrl(FLOWS_URL);
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            press('next', 'next');

            // Advance through create-flow → create-flow-dialog → editor-welcome quickly.
            clickAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlowDialog);
            await domObserved();
            const tourActions = TestBed.inject(CreateFlowTourActions);
            await router.navigateByUrl(FLOW_EDITOR_URL);
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.canvas);
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.domainButton);
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.flowSettingsButton);
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.saveButton);
            tourActions.notifyCreateFlowSubmitting();
            await domObserved();
            // editor-welcome → domain → flow-settings → open-node-palette
            press('next', 'next', 'next');

            const contextMenu = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.contextMenu);
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.pythonNodeMenuItem, { parent: contextMenu });
            await domObserved();
            // explore-node-palette sits between open-node-palette and pick-python-node — Next advances past it.
            press('next');
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.pythonNodeOnCanvas);
            await domObserved();
            const panel = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsPanel);
            const closeX = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsClose, { parent: panel });
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsName, { parent: panel });
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsInputList, { parent: panel });
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsOutputPath, { parent: panel });
            testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.nodeSettingsCodeEditor, { parent: panel });
            await domObserved();
            // node-settings-fields → name → input-list → output-path → code → close-node-panel.
            press('next', 'next', 'next', 'next', 'next');
            closeX.click();
            await domObserved();

            expect(testbed.service.activeStepId()).toBe('connect-nodes');

            // Simulate the editor registering its hasConnectionStartToLatestPython signal.
            const hasConnection = signal(false);
            tourActions.registerFlowEditor({ hasConnectionStartToLatestPython: hasConnection });
            expect(testbed.service.activeStepId()).toBe('connect-nodes');

            hasConnection.set(true);
            TestBed.tick();
            await domObserved();

            expect(testbed.service.activeStepId()).toBe('save');
        });
    });

    it('save step: Back goes to connect-nodes and removes the Start → Python connection via the facade', async () => {
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        const tourActions = TestBed.inject(CreateFlowTourActions);
        const removeConnection = vi
            .spyOn(tourActions, 'removeConnectionStartToLatestPython')
            .mockImplementation(() => undefined);
        const save = testbed.service.activeTour()?.steps.find((s) => s.id === 'save');

        expect(save?.back?.toStep).toBe('connect-nodes');
        save?.back?.onPress?.();
        expect(removeConnection).toHaveBeenCalledTimes(1);
    });
});
