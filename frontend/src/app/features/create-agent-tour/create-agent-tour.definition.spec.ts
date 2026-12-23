import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { tourAnchorSelector } from '../../core/guided-tour';
import { TourIntent, TourStepView } from '../../core/guided-tour/renderer/tour-renderer';
import { GuidedTourTestbed, setUpGuidedTourTestbed } from '../../core/guided-tour/testing/guided-tour-testing';
import { PermissionsService } from '../../services/auth/permissions.service';
import { renderSectionHeaderForTour } from '../../shared/components/section-header/section-header.testing';
import { stubResizeObserver } from '../agent-definitions/services/label-scope.testing';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CREATE_AGENT_TOUR_KEY, createCreateAgentTour } from './create-agent-tour.definition';
import { CreateAgentTourActions } from './create-agent-tour-actions.service';
import { CREATE_AGENT_TOUR_ANCHORS } from './create-agent-tour-anchors';

const AGENTS_URL = '/agents';

describe('Create Agent tour definition', () => {
    // The section header's label tooltip watches its size.
    stubResizeObserver();
    let testbed: GuidedTourTestbed;
    let router: Router;
    /** What the signed-in user may do with agents; no other resource is granted. */
    let agentActions: WritableSignal<readonly ActionCode[]>;

    beforeEach(() => {
        agentActions = signal([ActionCode.Read, ActionCode.Create, ActionCode.Update]);
        testbed = setUpGuidedTourTestbed({
            tours: [createCreateAgentTour],
            routes: [{ path: '**', children: [] }],
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Agents && agentActions().includes(action),
                    },
                },
            ],
        });
        // The Create Agent tour is only available once the quick-start tour has been completed.
        testbed.progressStore.completedTourKeys.set(new Set([QUICK_START_TOUR_KEY]));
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

    function press(...intents: TourIntent[]): void {
        intents.forEach((intent) => testbed.renderer().press(intent));
    }

    /** Lets a MutationObserver see a DOM change. */
    async function domObserved(): Promise<void> {
        await Promise.resolve();
        await Promise.resolve();
    }

    it('is offered only to a user who reads, creates and edits agents', () => {
        const isOffered = (): boolean => testbed.service.replayableTours().some((tour) => tour.key === 'create-agent');

        expect(isOffered()).toBe(true);
        agentActions.set([ActionCode.Read, ActionCode.Create]);
        expect(isOffered()).toBe(false);
        agentActions.set([ActionCode.Read, ActionCode.Update]);
        expect(isOffered()).toBe(false);
        agentActions.set([ActionCode.Create, ActionCode.Update]);
        expect(isOffered()).toBe(false);
    });

    it.each([
        { way: 'clicking the Agents "+"', byNext: false },
        { way: 'pressing Next', byNext: true },
    ])(
        'add-agent step: $way on the real section header opens the draft and moves on to Name it',
        async ({ byNext }) => {
            testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.sidenavAgents);
            const header = renderSectionHeaderForTour(ResourceCode.Agents, CREATE_AGENT_TOUR_ANCHORS.addAgent);
            const clicks: Event[] = [];
            header.addButton.addEventListener('click', (event) => clicks.push(event));
            await router.navigateByUrl(AGENTS_URL);
            await testbed.service.start(CREATE_AGENT_TOUR_KEY);
            press('next', 'next');
            expect(view().content.title).toBe('Create an agent');

            if (byNext) {
                press('next');
            } else {
                header.addButton.click();
            }
            testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.agentName);
            await domObserved();

            expect(clicks).toHaveLength(1);
            expect(view().content.title).toBe('Name it');
            header.destroy();
        }
    );

    it('holds on the draft name without Back until the agent is created, then walks to Finish and saves the tour', async () => {
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.sidenavAgents);
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.addAgent);
        await router.navigateByUrl(AGENTS_URL);
        await testbed.service.start(CREATE_AGENT_TOUR_KEY);
        press('next', 'next');
        expect(view().content.title).toBe('Create an agent');

        document.querySelector<HTMLElement>(tourAnchorSelector(CREATE_AGENT_TOUR_ANCHORS.addAgent))?.click();
        const draft = [
            CREATE_AGENT_TOUR_ANCHORS.agentName,
            CREATE_AGENT_TOUR_ANCHORS.llmConfig,
            CREATE_AGENT_TOUR_ANCHORS.instructions,
            CREATE_AGENT_TOUR_ANCHORS.surfaces,
        ].map((anchor) => testbed.appendAnchor(anchor));
        await domObserved();
        expect(view().content.title).toBe('Name it');
        // The name step hides Back — the only forward move is Next, which the step's onPress blurs the input.
        expect(view().buttons).toMatchObject({ next: 'Next', back: false });

        draft.forEach((element) => element.remove());
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.llmConfig);
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.instructions);
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.surfaces);
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.createdAgent);
        await domObserved();
        expect(view().content.title).toBe('Pick a model');

        press('next', 'next', 'next', 'next');
        expect(testbed.renderer().isDisposed).toBe(true);
        expect(testbed.progressStore.savedTourKeys).toEqual(['create-agent']);
    });

    it('model step: Back returns to Name it without being bounced forward, and Next continues to Pick a model', async () => {
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.sidenavAgents);
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.addAgent);
        await router.navigateByUrl(AGENTS_URL);
        await testbed.service.start(CREATE_AGENT_TOUR_KEY);
        press('next', 'next');
        // The name step's Next is gated on `canCreateAgent()`; without a name state it stays disabled, so the test
        // has to tell the facade a usable name is in the field before pressing Next on the name step.
        TestBed.inject(CreateAgentTourActions).setAgentNameState({ hasName: true, isDuplicate: false });
        await testbed.settle();
        press('next');
        // The agent-name anchor stays after creation; the created-agent wrapper gets its anchor only on creation.
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.agentName);
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.llmConfig);
        await domObserved();
        expect(view().content.title).toBe('Name it');

        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.createdAgent);
        await domObserved();
        expect(view().content.title).toBe('Pick a model');

        press('back');
        await domObserved();
        // Back-navigation sets `enteredViaBack` on the step, so the engine auto-ignores the already-present
        // createdAgent anchor on arrival — the step lands on Name it instead of bouncing forward.
        expect(view().content.title).toBe('Name it');

        press('next');
        await domObserved();
        // Next falls through to plain moveOn because the advance is already satisfied.
        expect(view().content.title).toBe('Pick a model');
    });

    it('name step: Next calls the registered blur handler and waits for the created agent to appear', async () => {
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.sidenavAgents);
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.addAgent);
        await router.navigateByUrl(AGENTS_URL);
        await testbed.service.start(CREATE_AGENT_TOUR_KEY);
        press('next', 'next', 'next');
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.agentName);
        await domObserved();
        expect(view().content.title).toBe('Name it');

        let blurCalls = 0;
        const tourActions = TestBed.inject(CreateAgentTourActions);
        const unregister = tourActions.registerAgentNameBlurrer(() => blurCalls++);
        // The name step's Next is gated on `canCreateAgent()`; a usable name state must be in the facade before it
        // will fire. The engine watches the predicate through an effect() whose first run is a no-op (the view already
        // baked in the initial value), so settle first to let the initial run land, then flip the state and settle
        // again so the effect sees the change and flips nextDisabled to false.
        await testbed.settle();
        tourActions.setAgentNameState({ hasName: true, isDuplicate: false });
        await testbed.settle();

        press('next');
        expect(blurCalls).toBe(1);
        // No createdAgent anchor yet — the step stays on Name it, nothing moves on.
        expect(view().content.title).toBe('Name it');

        unregister();
    });

    it('welcome step onEnter calls the registered draft discarder once', async () => {
        const discard = vi.fn();
        const tourActions = TestBed.inject(CreateAgentTourActions);
        const unregister = tourActions.registerDraftDiscarder(discard);

        await testbed.service.start(CREATE_AGENT_TOUR_KEY);

        expect(discard).toHaveBeenCalledTimes(1);
        expect(view().content.title).toBe('Create your first agent');

        unregister();
    });

    it('welcome step still starts the tour when no draft discarder is registered', async () => {
        // The Agents page is not mounted, so nothing has registered; the tour's `onEnter` must still start cleanly.
        await expect(testbed.service.start(CREATE_AGENT_TOUR_KEY)).resolves.not.toThrow();
        expect(view().content.title).toBe('Create your first agent');
    });

    describe('name step: Next gating', () => {
        async function arriveOnNameStep(): Promise<void> {
            testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.sidenavAgents);
            testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.addAgent);
            await router.navigateByUrl(AGENTS_URL);
            await testbed.service.start(CREATE_AGENT_TOUR_KEY);
            press('next', 'next', 'next');
            testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.agentName);
            await domObserved();
            // The engine's enabledWhen effect skips its first run (the initial value is baked into the shown view);
            // settle now so later state changes count as a change the effect picks up.
            await testbed.settle();
            expect(view().content.title).toBe('Name it');
        }

        it('disables Next when no agent-name state has been set', async () => {
            await arriveOnNameStep();

            expect(view().buttons.next).toBe('Next');
            expect(view().buttons.nextDisabled).toBe(true);
        });

        it('disables Next while the name is empty', async () => {
            await arriveOnNameStep();
            TestBed.inject(CreateAgentTourActions).setAgentNameState({ hasName: false, isDuplicate: false });
            await testbed.settle();

            expect(view().buttons.nextDisabled).toBe(true);
        });

        it('disables Next while the typed name is a duplicate', async () => {
            await arriveOnNameStep();
            TestBed.inject(CreateAgentTourActions).setAgentNameState({ hasName: true, isDuplicate: true });
            await testbed.settle();

            expect(view().buttons.nextDisabled).toBe(true);
        });

        it('enables Next on a usable name and pressing it calls the registered blur handler', async () => {
            await arriveOnNameStep();
            const tourActions = TestBed.inject(CreateAgentTourActions);
            tourActions.setAgentNameState({ hasName: true, isDuplicate: false });
            let blurCalls = 0;
            const unregister = tourActions.registerAgentNameBlurrer(() => blurCalls++);
            await testbed.settle();

            expect(view().buttons.nextDisabled).toBe(false);

            press('next');

            expect(blurCalls).toBe(1);
            unregister();
        });
    });
});
