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

    it('is registered under create-flow and labelled "Create Your First Flow" with the flows icon', async () => {
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        const tour = testbed.service.activeTour();

        expect(tour?.key).toBe('create-flow');
        expect(tour?.label).toBe('Create Your First Flow');
        expect(tour?.icon).toBe('flows');
        expect(tour?.autoStart).toBe('manual');
    });

    it('defines twelve steps in order', async () => {
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);

        expect(testbed.service.activeTour()?.steps.map((step) => step.id)).toEqual([
            'welcome',
            'open-flows',
            'create-flow',
            'editor-welcome',
            'domain',
            'flow-settings',
            'save',
            'save-status',
            'run',
            'sessions',
            'back-to-list',
            'done',
        ]);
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
        it('points at the Flows item as step 1 of 10; clicking it opens the Flows page, then points at Create flow', async () => {
            const flowsItem = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
            await router.navigateByUrl('/agents');
            await testbed.service.start(CREATE_FLOW_TOUR_KEY);
            press('next');

            expect(view().target).toBe(flowsItem);
            expect(view().side).toBe('right');
            expect(view().progress).toEqual({ current: 1, total: 10 });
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

    it('points at Create flow without Next, and moves on when it is clicked', async () => {
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
        const createFlowButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        await router.navigateByUrl(FLOWS_URL);
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        press('next', 'next');

        expect(view().content.title).toBe('Create a flow');
        expect(view().target).toBe(createFlowButton);
        expect(view().buttons.next).toBe(false);
        expect(view().progress).toEqual({ current: 2, total: 10 });

        createFlowButton.click();
        // Simulate the Create flow dialog submitting and the editor rendering: the Run button appears, and the
        // anchor-appears advance moves the tour on.
        await router.navigateByUrl(FLOW_EDITOR_URL);
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.runButton);
        await domObserved();

        expect(view().content.title).toBe('This is the flow editor');
    });

    it('stays on "Create a flow" if the user cancels the dialog — the editor never renders, so the Run anchor never appears', async () => {
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
        const createFlowButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        await router.navigateByUrl(FLOWS_URL);
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        press('next', 'next');
        expect(view().content.title).toBe('Create a flow');

        // User clicks Create flow, then Cancel in the dialog: no navigation, no Run anchor.
        createFlowButton.click();
        await domObserved();

        expect(view().content.title).toBe('Create a flow');
    });

    it('walks the editor with Next: welcome, domain, settings, save, save-status, run, sessions, back to list; Finish saves it', async () => {
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sidenavFlows);
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.backToList);
        await router.navigateByUrl(FLOWS_URL);
        await testbed.service.start(CREATE_FLOW_TOUR_KEY);
        press('next', 'next');

        clickAnchor(CREATE_FLOW_TOUR_ANCHORS.createFlow);
        await router.navigateByUrl(FLOW_EDITOR_URL);
        // The editor anchors appear together; the Run anchor's arrival advances past "Create a flow".
        const domainButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.domainButton);
        const flowSettingsButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.flowSettingsButton);
        const saveButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.saveButton);
        const saveStatus = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.saveStatus);
        const runButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.runButton);
        const sessionsButton = testbed.appendAnchor(CREATE_FLOW_TOUR_ANCHORS.sessionsButton);
        await domObserved();

        expect(view().content.title).toBe('This is the flow editor');
        expect(view().target).toBeNull();
        expect(view().buttons.back).toBe(false);
        expect(view().progress).toEqual({ current: 3, total: 10 });

        press('next');
        expect(view().content.title).toBe('Set up your inputs');
        expect(view().target).toBe(domainButton);
        expect(view().progress).toEqual({ current: 4, total: 10 });

        press('next');
        expect(view().content.title).toBe('Flow settings');
        expect(view().target).toBe(flowSettingsButton);
        expect(view().progress).toEqual({ current: 5, total: 10 });

        press('next');
        expect(view().content.title).toBe('Save and version your flow');
        expect(view().target).toBe(saveButton);
        expect(view().progress).toEqual({ current: 6, total: 10 });

        press('next');
        expect(view().content.title).toBe('Save status');
        expect(view().target).toBe(saveStatus);
        expect(view().progress).toEqual({ current: 7, total: 10 });

        press('next');
        expect(view().content.title).toBe('Run your flow');
        expect(view().target).toBe(runButton);
        expect(view().progress).toEqual({ current: 8, total: 10 });

        press('next');
        expect(view().content.title).toBe('Sessions');
        expect(view().target).toBe(sessionsButton);
        expect(view().progress).toEqual({ current: 9, total: 10 });

        press('next');
        expect(view().content.title).toBe('Back to your flows');
        expect(view().target).toBe(document.querySelector(tourAnchorSelector(CREATE_FLOW_TOUR_ANCHORS.backToList)));
        expect(view().progress).toEqual({ current: 10, total: 10 });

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
});
