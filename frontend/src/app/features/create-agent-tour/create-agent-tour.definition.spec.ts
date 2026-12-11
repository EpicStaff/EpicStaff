import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import { tourAnchorSelector } from '../../core/guided-tour';
import { TourIntent, TourStepView } from '../../core/guided-tour/renderer/tour-renderer';
import { GuidedTourTestbed, setUpGuidedTourTestbed } from '../../core/guided-tour/testing/guided-tour-testing';
import { PermissionsService } from '../../services/auth/permissions.service';
import { CREATE_AGENT_TOUR_KEY, createCreateAgentTour } from './create-agent-tour.definition';
import { CreateAgentTourActions } from './create-agent-tour-actions.service';
import { CREATE_AGENT_TOUR_ANCHORS } from './create-agent-tour-anchors';

const AGENTS_URL = '/agents';

describe('Create Agent tour definition', () => {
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

    it('add-agent step: Next clicks the Create agent button and moves on to Name it', async () => {
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.sidenavAgents);
        const addAgentButton = testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.addAgent);
        const clicks: Event[] = [];
        addAgentButton.addEventListener('click', (event) => clicks.push(event));
        await router.navigateByUrl(AGENTS_URL);
        await testbed.service.start(CREATE_AGENT_TOUR_KEY);
        press('next', 'next');
        expect(view().content.title).toBe('Create an agent');
        expect(view().buttons.next).toBe('Next');

        press('next');
        testbed.appendAnchor(CREATE_AGENT_TOUR_ANCHORS.agentName);
        await domObserved();

        expect(clicks).toHaveLength(1);
    });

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
        expect(view().buttons).toMatchObject({ next: 'Next' });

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
        press('next', 'next', 'next');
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
        // `skipIfAlreadyPresent` keeps the pre-existing createdAgent anchor from re-firing on arrival.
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

        press('next');
        expect(blurCalls).toBe(1);
        // No createdAgent anchor yet — the step stays on Name it, nothing moves on.
        expect(view().content.title).toBe('Name it');

        unregister();
    });
});
