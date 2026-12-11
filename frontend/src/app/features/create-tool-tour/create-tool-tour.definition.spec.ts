import { computed, Signal, signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { setUpGuidedTourTestbed } from '../../core/guided-tour/testing/guided-tour-testing';
import { PermissionsService } from '../../services/auth/permissions.service';
import { QUICK_START_TOUR_KEY } from '../quick-start-tour/quick-start-tour.definition';
import { CREATE_TOOL_TOUR_KEY, createCreateCustomToolTour } from './create-tool-tour.definition';
import { CreateCustomToolTourActions } from './create-tool-tour-actions.service';
import { CREATE_TOOL_TOUR_ANCHORS, CREATE_TOOL_TOUR_KEY as ANCHORS_KEY } from './create-tool-tour-anchors';

/**
 * Stand-in for CreateCustomToolTourActions. The real facade is thin indirection to the Create Custom Tool dialog and
 * parameters-table-view: each surface calls `register(handles)` once. For the tour definition we only care about the
 * derived signals the definition reads (as gates on Next and the `goto` resolve) and the action methods it calls on
 * press. Expose writable signals the spec can steer, and vi.fn() spies for every action method the definition names.
 */
class FakeCreateCustomToolTourActions {
    // Signals the definition reads.
    readonly hasFirstUserInputRowSignal: WritableSignal<boolean> = signal(false);
    readonly hasFirstUserInputRow: Signal<boolean> = computed(() => this.hasFirstUserInputRowSignal());
    readonly hasNameSignal: WritableSignal<boolean> = signal(false);
    readonly hasName: Signal<boolean> = computed(() => this.hasNameSignal());
    readonly hasDescriptionSignal: WritableSignal<boolean> = signal(false);
    readonly hasDescription: Signal<boolean> = computed(() => this.hasDescriptionSignal());
    readonly firstUserInputRowNameIsValidSignal: WritableSignal<boolean> = signal(false);
    readonly firstUserInputRowNameIsValid: Signal<boolean> = computed(() => this.firstUserInputRowNameIsValidSignal());
    readonly firstChildUserInputRowNameIsValidSignal: WritableSignal<boolean> = signal(false);
    readonly firstChildUserInputRowNameIsValid: Signal<boolean> = computed(() =>
        this.firstChildUserInputRowNameIsValidSignal()
    );
    readonly firstChildUserInputRowDefaultValueHasValueSignal: WritableSignal<boolean> = signal(false);
    readonly firstChildUserInputRowDefaultValueHasValue: Signal<boolean> = computed(() =>
        this.firstChildUserInputRowDefaultValueHasValueSignal()
    );

    // Action methods the definition calls (from Next onPress, Back onPress, onEnter).
    readonly closeCreateToolDialog = vi.fn();
    readonly openToolsCustomTab = vi.fn();
    readonly backToTopLevel = vi.fn();
    readonly closeOpenTypeDropdown = vi.fn();
    readonly setParametersTableMode = vi.fn<(on: boolean) => void>();
}

describe('Create Tool tour definition', () => {
    let toolsActions: WritableSignal<readonly ActionCode[]>;
    let fakeTourActions: FakeCreateCustomToolTourActions;

    function setUp(): ReturnType<typeof setUpGuidedTourTestbed> {
        return setUpGuidedTourTestbed({
            tours: [createCreateCustomToolTour],
            routes: [
                { path: 'tools', children: [] },
                { path: 'tools/custom', children: [] },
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
                { provide: CreateCustomToolTourActions, useValue: fakeTourActions },
            ],
        });
    }

    function buildTour() {
        // Build via the registration path so the definition runs in an injection context. The returned tour is a plain
        // object: step properties can be inspected directly.
        const testbed = setUp();
        testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
        const tour = TestBed.runInInjectionContext(createCreateCustomToolTour);
        testbed.cleanUp();
        return tour;
    }

    beforeEach(() => {
        toolsActions = signal([ActionCode.Read, ActionCode.Create]);
        fakeTourActions = new FakeCreateCustomToolTourActions();
    });

    // =================================================================================================================
    // Registration, shape and landmark step ids
    // =================================================================================================================

    it('is registered under the key exported from the anchors module', async () => {
        const testbed = setUp();
        testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);

        await testbed.service.start(CREATE_TOOL_TOUR_KEY);
        const tour = testbed.service.activeTour();

        // The key lives in the anchors module (so the facade can read it without a circular import). The definition
        // re-exports it; both paths must agree.
        expect(CREATE_TOOL_TOUR_KEY).toBe(ANCHORS_KEY);
        expect(tour?.key).toBe(ANCHORS_KEY);
        expect(tour?.label).toBe('Create Tool');
        expect(tour?.icon).toBe('tools');
        expect(tour?.autoStart).toBe('manual');

        testbed.cleanUp();
    });

    it('has unique step ids and includes every current landmark of the walkthrough', () => {
        const tour = buildTour();
        const ids = tour.steps.map((step) => step.id);

        // Uniqueness — a duplicated id silently breaks `back.toStep` targeting and the progress counter.
        expect(new Set(ids).size).toBe(ids.length);

        // Landmark coverage — the ids the facade, breadcrumb anchor and drill flow depend on. Don't hardcode the full
        // count or order; the walkthrough's internal pacing may add non-landmark steps without breaking this test.
        const landmarks = [
            'open-tools',
            'tools-list-create',
            'name',
            'description',
            'user-input-section',
            'add-user-input',
            'row-name',
            'row-type-open',
            'row-type-pick-object',
            'define-fields',
            'add-child-user-input',
            'child-row-name',
            'child-row-value',
            'breadcrumbs-overview',
            'drill-home',
            'save',
        ];
        for (const landmark of landmarks) {
            expect(ids).toContain(landmark);
        }
    });

    // =================================================================================================================
    // Availability — permissions and Quick Start gate
    // =================================================================================================================

    describe('isAvailable', () => {
        it('is unavailable when Quick Start has not been completed', () => {
            const testbed = setUp();
            testbed.progressStore.signIn(1, []);

            expect(testbed.service.replayableTours().some((tour) => tour.key === CREATE_TOOL_TOUR_KEY)).toBe(false);

            testbed.cleanUp();
        });

        it('is unavailable when Tools.Read is missing', () => {
            const testbed = setUp();
            testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
            toolsActions.set([ActionCode.Create]);

            expect(testbed.service.replayableTours().some((tour) => tour.key === CREATE_TOOL_TOUR_KEY)).toBe(false);

            testbed.cleanUp();
        });

        it('is unavailable when Tools.Create is missing', () => {
            const testbed = setUp();
            testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
            toolsActions.set([ActionCode.Read]);

            expect(testbed.service.replayableTours().some((tour) => tour.key === CREATE_TOOL_TOUR_KEY)).toBe(false);

            testbed.cleanUp();
        });

        it('is available with Tools.Read + Tools.Create and Quick Start completed', () => {
            const testbed = setUp();
            testbed.progressStore.signIn(1, [QUICK_START_TOUR_KEY]);
            toolsActions.set([ActionCode.Read, ActionCode.Create]);

            expect(testbed.service.replayableTours().some((tour) => tour.key === CREATE_TOOL_TOUR_KEY)).toBe(true);

            testbed.cleanUp();
        });
    });

    // =================================================================================================================
    // Welcome step
    // =================================================================================================================

    it('welcome: floats at centre, hides Back, offers Skip, does not count toward progress', () => {
        const tour = buildTour();
        const step = tour.steps.find((s) => s.id === 'welcome')!;

        expect(step.floating).toBe('center');
        expect(step.target).toBeUndefined();
        expect(step.buttons?.back).toBe(false);
        expect(step.buttons?.skip).toBe('Skip');
        expect(step.showProgress).toBeFalsy();
    });

    // =================================================================================================================
    // open-tools — Next force-navigates via the facade and still allows a target click to advance
    // =================================================================================================================

    describe('open-tools step', () => {
        it('has a navigation advance into /tools/custom with target-click enabled', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'open-tools')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.sidenavTools);
            expect(step.advance?.kind).toBe('navigation');
            if (step.advance?.kind === 'navigation') {
                expect(step.advance.url).toBe('/tools/custom');
                expect(step.advance.followNavigationsInto).toBe('/tools');
                expect(step.advance.onTargetClick).toBe(true);
            }
            expect(step.showProgress).toBe(true);
        });

        it('Next onPress routes through the facade openToolsCustomTab (so a last-visited MCP tab is overridden)', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'open-tools')!;
            const next = step.buttons?.next;

            // The button spec must be the onPress variant — not clicksTarget (sidenav click lands on /tools which
            // redirects) and not a bare label (that would make Next a no-op for the navigation force).
            expect(typeof next === 'object' && next && 'onPress' in next).toBe(true);
            if (typeof next === 'object' && next && 'onPress' in next) {
                expect(next.label).toBe('Next');
                next.onPress();
                expect(fakeTourActions.openToolsCustomTab).toHaveBeenCalledTimes(1);
            }
        });
    });

    // =================================================================================================================
    // Dialog-anchored steps — targets and Back edges
    // =================================================================================================================

    describe('dialog steps', () => {
        it('tools-list-create: advance when the dialog anchor appears, Back jumps to open-tools', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'tools-list-create')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.createToolButton);
            expect(step.advance?.kind).toBe('anchor-appears');
            if (step.advance?.kind === 'anchor-appears') {
                expect(step.advance.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.dialog);
            }
            expect(step.back?.toStep).toBe('open-tools');
        });

        it('name: targets the Name field and Back closes the dialog via the facade', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'name')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.nameField);
            expect(step.back?.toStep).toBe('tools-list-create');

            step.back?.onPress?.();
            expect(fakeTourActions.closeCreateToolDialog).toHaveBeenCalledTimes(1);
        });

        it('description: targets the description toggle, Back jumps to name', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'description')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.descriptionToggle);
            expect(step.back?.toStep).toBe('name');
        });

        it('user-input-section: non-interactive (the + button is blocked here) and goto branches on hasFirstUserInputRow', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'user-input-section')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.userInputSection);
            expect(step.target?.interactive).toBe(false);
            expect(step.back?.toStep).toBe('description');

            expect(step.advance?.kind).toBe('goto');
            if (step.advance?.kind === 'goto') {
                fakeTourActions.hasFirstUserInputRowSignal.set(false);
                expect(step.advance.resolve()).toBe('add-user-input');
                fakeTourActions.hasFirstUserInputRowSignal.set(true);
                expect(step.advance.resolve()).toBe('row-name');
            }
        });
    });

    // =================================================================================================================
    // Add-row, naming and type picker
    // =================================================================================================================

    describe('row steps', () => {
        it('add-user-input: target-click advance, Back jumps to user-input-section', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'add-user-input')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.userInputAddButton);
            expect(step.advance?.kind).toBe('target-click');
            if (step.advance?.kind === 'target-click') {
                expect(step.advance.timing).toBe('after-target');
            }
            expect(step.back?.toStep).toBe('user-input-section');
        });

        it('row-type-open: anchor-appears on the type dropdown, Back jumps to row-name', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'row-type-open')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.userInputRowType);
            expect(step.advance?.kind).toBe('anchor-appears');
            if (step.advance?.kind === 'anchor-appears') {
                expect(step.advance.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.userInputRowTypeDropdown);
            }
            expect(step.back?.toStep).toBe('row-name');
        });

        it('row-type-pick-object: targets the object option, Back closes the open dropdown via the facade', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'row-type-pick-object')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.userInputRowTypeObject);
            expect(step.advance?.kind).toBe('target-click');
            expect(step.back?.toStep).toBe('row-type-open');

            step.back?.onPress?.();
            expect(fakeTourActions.closeOpenTypeDropdown).toHaveBeenCalledTimes(1);
        });

        it('define-fields: anchor-appears on the breadcrumb-home (the drilled-in view), Back jumps to row-type-open', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'define-fields')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.userInputRowFields);
            expect(step.advance?.kind).toBe('anchor-appears');
            if (step.advance?.kind === 'anchor-appears') {
                expect(step.advance.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.breadcrumbHome);
            }
            expect(step.back?.toStep).toBe('row-type-open');
        });
    });

    // =================================================================================================================
    // Nested (drilled-in) steps — Back un-drills via the facade
    // =================================================================================================================

    describe('nested steps', () => {
        it('add-child-user-input: anchor-appears on child row name, Back un-drills via backToTopLevel', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'add-child-user-input')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.childUserInputAddButton);
            expect(step.advance?.kind).toBe('anchor-appears');
            if (step.advance?.kind === 'anchor-appears') {
                expect(step.advance.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.childUserInputRowName);
            }
            expect(step.back?.toStep).toBe('define-fields');

            step.back?.onPress?.();
            expect(fakeTourActions.backToTopLevel).toHaveBeenCalledTimes(1);
        });

        it('child-row-name: Back un-drills via backToTopLevel (one drilled step back would auto-re-advance)', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'child-row-name')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.childUserInputRowName);
            expect(step.back?.toStep).toBe('define-fields');

            step.back?.onPress?.();
            expect(fakeTourActions.backToTopLevel).toHaveBeenCalledTimes(1);
        });

        it('child-row-value: Back jumps to child-row-name (no un-drill — the child row is still there)', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'child-row-value')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.childUserInputRowDefaultValue);
            expect(step.back?.toStep).toBe('child-row-name');
            // No facade-side effect on this Back.
            step.back?.onPress?.();
            expect(fakeTourActions.backToTopLevel).not.toHaveBeenCalled();
        });

        it('breadcrumbs-overview: non-interactive, Back jumps to child-row-value', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'breadcrumbs-overview')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.breadcrumbNav);
            expect(step.target?.interactive).toBe(false);
            expect(step.back?.toStep).toBe('child-row-value');
        });

        it('drill-home: target-click after-target advance, Back jumps to breadcrumbs-overview', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'drill-home')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.breadcrumbHome);
            expect(step.advance?.kind).toBe('target-click');
            if (step.advance?.kind === 'target-click') {
                expect(step.advance.timing).toBe('after-target');
            }
            expect(step.back?.toStep).toBe('breadcrumbs-overview');
            expect(step.buttons?.back).toBe('Back');
        });
    });

    // =================================================================================================================
    // Table / JSON toggle, Python editor, and the final save step
    // =================================================================================================================

    describe('final steps', () => {
        it('table-toggle: Next onPress flips Table mode off via the facade; advance is anchor-appears on the JSON editor', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'table-toggle')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.tableToggle);
            expect(step.advance?.kind).toBe('anchor-appears');
            if (step.advance?.kind === 'anchor-appears') {
                expect(step.advance.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.jsonEditor);
            }

            const next = step.buttons?.next;
            expect(typeof next === 'object' && next && 'onPress' in next).toBe(true);
            if (typeof next === 'object' && next && 'onPress' in next) {
                next.onPress();
                expect(fakeTourActions.setParametersTableMode).toHaveBeenCalledWith(false);
            }
        });

        it('json-editor: Back flips Table mode back on and jumps to table-toggle', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'json-editor')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.jsonEditor);
            expect(step.target?.interactive).toBe(false);
            expect(step.back?.toStep).toBe('table-toggle');

            step.back?.onPress?.();
            expect(fakeTourActions.setParametersTableMode).toHaveBeenCalledWith(true);
        });

        it('python-editor: non-interactive, Back jumps to json-editor', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'python-editor')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.pythonEditor);
            expect(step.target?.interactive).toBe(false);
            expect(step.back?.toStep).toBe('json-editor');
        });

        it('save: Finish clicks the real Save button (no onPress — the button handler runs submit itself)', () => {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === 'save')!;

            expect(step.target?.anchor).toBe(CREATE_TOOL_TOUR_ANCHORS.saveButton);
            expect(step.advance?.kind).toBe('target-click');
            expect(step.back?.toStep).toBe('python-editor');

            const next = step.buttons?.next;
            expect(typeof next === 'object' && next && 'clicksTarget' in next).toBe(true);
            if (typeof next === 'object' && next) {
                expect(next.label).toBe('Finish');
                // clicksTarget is mutually exclusive with onPress — Finish just proxies the click onto the Save button
                // whose own handler submits the form.
                expect('onPress' in next).toBe(false);
            }
        });
    });

    // =================================================================================================================
    // Progress
    // =================================================================================================================

    it('every step from open-tools onward sets showProgress: true; welcome does not', () => {
        const tour = buildTour();
        const counted = tour.steps.filter((s) => s.id !== 'welcome');
        for (const step of counted) {
            expect(step.showProgress).toBe(true);
        }
        expect(tour.steps.find((s) => s.id === 'welcome')?.showProgress).toBeFalsy();
    });

    // =================================================================================================================
    // Next gates — enabledWhen flips with the facade signals
    // =================================================================================================================

    describe('Next enabledWhen gates', () => {
        function nextGate(id: string): () => boolean {
            const tour = buildTour();
            const step = tour.steps.find((s) => s.id === id)!;
            const next = step.buttons?.next;
            if (
                typeof next !== 'object' ||
                !next ||
                !('enabledWhen' in next) ||
                typeof next.enabledWhen !== 'function'
            ) {
                throw new Error(`Step ${id} has no enabledWhen Next gate`);
            }
            return next.enabledWhen;
        }

        it('name: disabled while hasName is false, enabled once it is true', () => {
            const enabled = nextGate('name');
            fakeTourActions.hasNameSignal.set(false);
            expect(enabled()).toBe(false);
            fakeTourActions.hasNameSignal.set(true);
            expect(enabled()).toBe(true);
        });

        it('description: disabled while hasDescription is false, enabled once it is true', () => {
            const enabled = nextGate('description');
            fakeTourActions.hasDescriptionSignal.set(false);
            expect(enabled()).toBe(false);
            fakeTourActions.hasDescriptionSignal.set(true);
            expect(enabled()).toBe(true);
        });

        it('row-name: disabled while the Python-identifier name is invalid, enabled once valid', () => {
            const enabled = nextGate('row-name');
            fakeTourActions.firstUserInputRowNameIsValidSignal.set(false);
            expect(enabled()).toBe(false);
            fakeTourActions.firstUserInputRowNameIsValidSignal.set(true);
            expect(enabled()).toBe(true);
        });

        it('child-row-name: disabled while the nested name is invalid, enabled once valid', () => {
            const enabled = nextGate('child-row-name');
            fakeTourActions.firstChildUserInputRowNameIsValidSignal.set(false);
            expect(enabled()).toBe(false);
            fakeTourActions.firstChildUserInputRowNameIsValidSignal.set(true);
            expect(enabled()).toBe(true);
        });

        it('child-row-value: disabled while the default value is empty, enabled once it has a value', () => {
            const enabled = nextGate('child-row-value');
            fakeTourActions.firstChildUserInputRowDefaultValueHasValueSignal.set(false);
            expect(enabled()).toBe(false);
            fakeTourActions.firstChildUserInputRowDefaultValueHasValueSignal.set(true);
            expect(enabled()).toBe(true);
        });
    });
});
