import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { ActionCode, ResourceCode } from '@shared/models';

import type { TourContent, TourDefinition, TourParagraph, TourStep } from '../../core/guided-tour';
import { setUpGuidedTourTestbed } from '../../core/guided-tour/testing/guided-tour-testing';
import { PermissionsService } from '../../services/auth/permissions.service';
import { renderSectionHeaderForTour } from '../../shared/components/section-header/section-header.testing';
import { stubResizeObserver } from '../agent-definitions/services/label-scope.testing';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CREATE_TOOL_TOUR_KEY, createCreateCustomToolTour } from './create-tool-tour.definition';
import { CREATE_TOOL_TOUR_ANCHORS } from './create-tool-tour-anchors';

type Advance = 'next' | 'navigation' | 'target-click' | 'goto' | 'anchor-appears';

/** The approved walkthrough, in order: what each step says and how it moves on. */
const APPROVED_STEPS: readonly { title: string; body: string; targeted: boolean; advance: Advance }[] = [
    {
        title: 'Create your first custom tool',
        body: 'Custom tools are Python functions you give your agents to call. They take arguments from the agent, call APIs and return data your flow uses downstream.',
        targeted: false,
        advance: 'next',
    },
    {
        title: 'Open Agents',
        body: 'Click Agents in the navigation. Your tools live in its Tools section — the custom ones you build, the built-in ones that ship with EpicStaff, and the MCP ones you connect.',
        targeted: true,
        advance: 'navigation',
    },
    { title: 'Add a tool', body: 'Press + to add a tool.', targeted: true, advance: 'target-click' },
    {
        title: 'Choose Python',
        body: 'Python starts a custom tool you write yourself. MCP connects a tool from an MCP server instead.',
        targeted: true,
        advance: 'target-click',
    },
    {
        title: 'Name your tool',
        body: 'Give it a short, descriptive name. Agents see this name when they choose a tool to call, so make it tell them what the tool does.',
        targeted: true,
        advance: 'next',
    },
    {
        title: 'Describe what the tool does',
        body: 'Open Description and write a sentence or two. The agent reads it to decide when to call the tool — a clear description means fewer wrong calls.',
        targeted: true,
        advance: 'next',
    },
    {
        title: 'Agent values',
        body: "The agent fills these in each time it calls the tool — think of them as the tool's call arguments. Use them for values the agent decides at runtime, like a search query or the id of a record it just read.",
        targeted: true,
        advance: 'next',
    },
    { title: 'Add an agent value', body: 'Press + to add one.', targeted: true, advance: 'target-click' },
    {
        title: 'Give the value a name',
        body: 'Name it the way the Python function will read it — this is the keyword argument your code receives.',
        targeted: true,
        advance: 'next',
    },
    {
        title: 'Pick a type',
        body: "Choose the value's type: string, number, boolean or array. Keep string for this walkthrough.",
        targeted: true,
        advance: 'next',
    },
    {
        title: 'Mark it required',
        body: 'Turn it on if the agent must always send this value. Leave it off and the agent may skip it.',
        targeted: true,
        advance: 'next',
    },
    {
        title: 'The Python that runs',
        body: "Write the function the agent calls. It receives the values you declared above as keyword arguments and returns a value the agent sees as the tool's result. Your tool saves itself as you edit — the status at the top shows when it is saved.",
        targeted: true,
        advance: 'next',
    },
];

const paragraphText = (paragraph: TourParagraph): string =>
    typeof paragraph === 'string' ? paragraph : paragraph.map((run) => run.text).join('');

function contentOf(step: TourStep): TourContent {
    return typeof step.content === 'function' ? step.content({ targetAttribute: () => null }) : step.content;
}

const bodyOf = (content: TourContent): string => content.body.map(paragraphText).join(' ');

describe('Create Tool tour', () => {
    // The section header's label tooltip watches its size.
    stubResizeObserver();
    let toolsActions: WritableSignal<readonly ActionCode[]>;

    function setUp(): ReturnType<typeof setUpGuidedTourTestbed> {
        return setUpGuidedTourTestbed({
            tours: [createCreateCustomToolTour],
            routes: [
                { path: 'agents', children: [] },
                { path: '**', children: [] },
            ],
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Tools && toolsActions().includes(action),
                    },
                },
            ],
        });
    }

    function buildTour(): TourDefinition {
        const testbed = setUp();
        testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
        const tour = TestBed.runInInjectionContext(createCreateCustomToolTour);
        testbed.cleanUp();
        return tour;
    }

    beforeEach(() => {
        toolsActions = signal([ActionCode.Read, ActionCode.Create]);
    });

    it('is the manual "Create Tool" tour under its key', () => {
        const tour = buildTour();

        expect([tour.key, tour.label, tour.autoStart]).toEqual(['create-tool', 'Create Tool', 'manual']);
        expect(CREATE_TOOL_TOUR_KEY).toBe('create-tool');
    });

    it.each([
        {
            case: 'Tools read + create, Quick Start completed',
            actions: [ActionCode.Read, ActionCode.Create],
            completed: [QUICK_START_TOUR_KEY],
            available: true,
        },
        {
            case: 'Quick Start not completed',
            actions: [ActionCode.Read, ActionCode.Create],
            completed: [],
            available: false,
        },
        { case: 'no Tools read', actions: [ActionCode.Create], completed: [QUICK_START_TOUR_KEY], available: false },
        { case: 'no Tools create', actions: [ActionCode.Read], completed: [QUICK_START_TOUR_KEY], available: false },
    ])(
        'is offered only with Tools read + create and Quick Start completed: $case',
        ({ actions, completed, available }) => {
            const testbed = setUp();
            toolsActions.set(actions);
            testbed.progressStore.signIn(1, completed);

            expect(testbed.service.replayableTours().some((tour) => tour.key === CREATE_TOOL_TOUR_KEY)).toBe(available);

            testbed.cleanUp();
        }
    );

    it('walks exactly the approved twelve steps, in order, with their copy and advance rules', () => {
        const steps = buildTour().steps;
        const ids = steps.map((step) => step.id);

        expect(
            steps.map((step, index) => {
                const content = contentOf(step);
                const advance = step.advance ?? { kind: 'next' as const };
                return {
                    title: content.title,
                    body: bodyOf(content),
                    targeted: step.target !== undefined,
                    // A goto that lands on the following step is still a plain Next for the user.
                    advance: advance.kind === 'goto' && advance.resolve() === ids[index + 1] ? 'next' : advance.kind,
                };
            })
        ).toEqual(APPROVED_STEPS);
        expect(new Set(ids).size).toBe(12);
    });

    it('points each step at its element on the Agents page', () => {
        const steps = buildTour().steps;

        expect(steps.map((step) => step.target?.anchor)).toEqual([
            undefined,
            CREATE_TOOL_TOUR_ANCHORS.sidenavAgents,
            CREATE_TOOL_TOUR_ANCHORS.addTool,
            CREATE_TOOL_TOUR_ANCHORS.addPythonTool,
            CREATE_TOOL_TOUR_ANCHORS.nameField,
            CREATE_TOOL_TOUR_ANCHORS.description,
            CREATE_TOOL_TOUR_ANCHORS.agentValuesSection,
            CREATE_TOOL_TOUR_ANCHORS.agentValuesAddButton,
            CREATE_TOOL_TOUR_ANCHORS.agentValueName,
            CREATE_TOOL_TOUR_ANCHORS.agentValueType,
            CREATE_TOOL_TOUR_ANCHORS.agentValueRequired,
            CREATE_TOOL_TOUR_ANCHORS.pythonEditor,
        ]);
        expect(steps[0].floating ?? 'center').toBe('center');
    });

    it('finishes on the code editor step', () => {
        const lastNext = buildTour().steps[11].buttons?.next;
        const label =
            typeof lastNext === 'object' && lastNext !== null && 'label' in lastNext ? lastNext.label : lastNext;

        expect(label ?? 'Finish').toBe('Finish');
    });

    it.each([
        { way: 'clicking the Tools "+"', byNext: false },
        { way: 'pressing Next', byNext: true },
    ])(
        'takes the user to the Agents page Tools section, then on by $way and clicking Python to the gated name step',
        async ({ byNext }) => {
            const testbed = setUp();
            testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
            const header = renderSectionHeaderForTour(ResourceCode.Tools, CREATE_TOOL_TOUR_ANCHORS.addTool);
            const pythonItem = testbed.appendAnchor(CREATE_TOOL_TOUR_ANCHORS.addPythonTool);
            testbed.appendAnchor(CREATE_TOOL_TOUR_ANCHORS.nameField);

            await testbed.service.start(CREATE_TOOL_TOUR_KEY);
            await testbed.settle();
            testbed.renderer().press('next');
            await testbed.settle();
            expect(testbed.renderer().view?.content.title).toBe('Open Agents');

            testbed.renderer().press('next');
            await testbed.settle();
            await testbed.settle();
            expect(TestBed.inject(Router).url).toBe('/agents?section=tools');
            expect(testbed.renderer().view?.content.title).toBe('Add a tool');

            if (byNext) {
                testbed.renderer().press('next');
            } else {
                header.addButton.click();
            }
            await testbed.settle();
            expect(testbed.renderer().view?.content.title).toBe('Choose Python');

            pythonItem.click();
            await testbed.settle();
            expect(testbed.renderer().view?.content.title).toBe('Name your tool');
            // No name typed yet.
            expect(testbed.renderer().view?.buttons.nextDisabled).toBe(true);

            testbed.cleanUp();
            header.destroy();
        }
    );
});
