import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';
import { NEVER } from 'rxjs';

import { GraphDto } from '../../../../features/flows/models/graph.model';
import { FlowsApiService } from '../../../../features/flows/services/flows-api.service';
import { ToastService } from '../../../../services/notifications';
import { ScheduleTriggerNodeModel } from '../../../core/models/node.model';
import { ScheduleIntervalUnit } from '../../../core/models/schedule-trigger.model';
import { FlowService } from '../../../services/flow.service';
import { NodeFactoryService } from '../../../services/node-factory.service';
import { SavedFlowStateService } from '../../../services/saved-flow-state.service';
import { ScheduleTriggerRuntimeService } from '../../../services/schedule-trigger-runtime.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { buildFlowModelFromGraphDto } from '../../../utils/load/build-flow-model-from-graph-dto';
import { cloneFlowState, getNodeDiff, hasTriggerNodeWrites } from '../../../utils/save';
import { withGraphScheduleTriggerRuntimeState } from '../../../utils/save/schedule-trigger-runtime-state';
import { liveGraph } from '../../../utils/testing/live-graph.fixture';
import {
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../../../utils/testing/permissions.fixture';
import { ScheduleTriggerNodePanelComponent } from './schedule-trigger-node-panel.component';

// A node without a backendId — what a version preview renders — must never reach the
// schedule API: not on open, not from the poll timer, not after a graph save.
const unsavedScheduleNode: ScheduleTriggerNodeModel = {
    id: 'schedule-1',
    backendId: null,
    nodeUuid: 'node-uuid-schedule-1',
    type: NodeType.SCHEDULE_TRIGGER,
    node_name: 'Schedule #1',
    data: {
        isActive: true,
        runMode: 'repeat',
        startDateTime: '2026-07-01T12:00:00',
        intervalEvery: 1,
        intervalUnit: 'hours',
        weekdays: [],
        endType: 'never',
        endDateTime: null,
        maxRuns: null,
        timezone: 'Europe/Kyiv',
        nextRunDateTime: null,
    },
    position: { x: 0, y: 0 },
    ports: null,
    size: { width: 200, height: 100 },
    input_map: {},
    output_variable_path: null,
};

/** jsdom has no ResizeObserver, which the overflow tooltips rendered here (as in app-select) need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('ScheduleTriggerNodePanelComponent with backendId null', () => {
    afterEach(() => vi.useRealTimers());

    it('never calls getScheduleTriggerNode', () => {
        vi.useFakeTimers();
        const getScheduleTriggerNode = vi.fn();
        TestBed.configureTestingModule({
            providers: [{ provide: FlowsApiService, useValue: { getScheduleTriggerNode } }],
        });
        TestBed.overrideComponent(ScheduleTriggerNodePanelComponent, { set: { template: '', imports: [] } });

        const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', unsavedScheduleNode);
        fixture.detectChanges();

        vi.advanceTimersByTime(10 * 60_000);
        TestBed.inject(SidePanelService).notifyGraphSaved();
        vi.advanceTimersByTime(10 * 60_000);

        expect(getScheduleTriggerNode).not.toHaveBeenCalled();
        fixture.destroy();
    });

    it('disables the timezone selector when the panel form is disabled (read-only preview)', () => {
        TestBed.configureTestingModule({
            providers: [{ provide: FlowsApiService, useValue: { getScheduleTriggerNode: vi.fn() } }],
        });
        const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', unsavedScheduleNode);
        fixture.detectChanges();

        fixture.componentInstance.form.disable({ emitEvent: false });
        fixture.detectChanges();

        const timezoneButton = fixture.nativeElement.querySelector('.tz-selector__btn') as HTMLButtonElement;
        expect(timezoneButton).not.toBeNull();
        expect(timezoneButton.disabled).toBe(true);
        fixture.destroy();
    });
});

describe('ScheduleTriggerNodePanelComponent naming', () => {
    function updatedName(nodeName: string): string {
        TestBed.configureTestingModule({
            providers: [{ provide: FlowsApiService, useValue: { getScheduleTriggerNode: vi.fn() } }],
        });
        TestBed.overrideComponent(ScheduleTriggerNodePanelComponent, { set: { template: '', imports: [] } });
        const node = { ...unsavedScheduleNode, id: 'schedule-2', node_name: nodeName, nodeNumber: 2 };
        TestBed.inject(FlowService).setFlow({
            nodes: [{ ...unsavedScheduleNode, node_name: 'Every hour', nodeNumber: 1 }, node],
            connections: [],
        });
        const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        const name = fixture.componentInstance.createUpdatedNode().node_name;
        fixture.destroy();
        return name;
    }

    // The node's schedule is every hour; another node is already called "Every hour".
    it.each(['Schedule Trigger', 'Schedule Trigger #4', 'Every hour #2', 'Every day'])(
        'renames auto-generated "%s" after its schedule, with no suffix, even when the name is taken',
        (nodeName) => {
            expect(updatedName(nodeName)).toBe('Every hour');
        }
    );

    it('keeps a name the user gave it', () => {
        expect(updatedName('Nightly import')).toBe('Nightly import');
    });
});

describe('ScheduleTriggerNodePanelComponent with a node just dropped on the canvas', () => {
    afterEach(() => vi.useRealTimers());

    function openFreshNode() {
        vi.useFakeTimers();
        vi.setSystemTime(new Date(2026, 9, 23, 12, 41, 7));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                { provide: FlowsApiService, useValue: { getScheduleTriggerNode: vi.fn() } },
            ],
        });
        TestBed.overrideComponent(ScheduleTriggerNodePanelComponent, { set: { template: '', imports: [] } });
        // After the component override: granting permissions instantiates the test module.
        // Without Flows:Use a trigger node is read-only and the panel disables its whole form.
        grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE });
        const node = TestBed.inject(NodeFactoryService).createNode(
            NodeType.SCHEDULE_TRIGGER
        ) as ScheduleTriggerNodeModel;
        // Hours later: the panel must show the start the canvas shows, not a new one.
        vi.setSystemTime(new Date(2026, 9, 23, 16, 5, 0));
        const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        return fixture;
    }

    it('shows the name, start and inactive state the canvas shows', () => {
        const fixture = openFreshNode();
        const form = fixture.componentInstance.form;

        expect(form.get('node_name')!.value).toBe('Once on 23 Oct 2026 at 13-00');
        expect(form.get('start_date')!.value).toBe('23.10.2026');
        expect(form.get('start_time')!.value).toBe('13:00');
        expect(form.get('is_active')!.value).toBe(false);
        expect(form.get('is_active')!.enabled).toBe(true);
        expect(fixture.componentInstance.isDirty()).toBe(false);
        fixture.destroy();
    });

    it('saves it unchanged when nothing was edited', () => {
        const fixture = openFreshNode();

        const saved = fixture.componentInstance.createUpdatedNode();

        expect(saved.node_name).toBe('Once on 23 Oct 2026 at 13-00');
        expect(saved.data.startDateTime).toBe('2026-10-23T13:00:00');
        expect(saved.data.isActive).toBe(false);
        fixture.destroy();
    });

    it('renames it after a new start time', () => {
        const fixture = openFreshNode();

        fixture.componentInstance.form.get('start_time')!.setValue('15:30');
        const saved = fixture.componentInstance.createUpdatedNode();

        expect(saved.node_name).toBe('Once on 23 Oct 2026 at 15-30');
        fixture.destroy();
    });
});

describe('ScheduleTriggerNodePanelComponent permissions', () => {
    // Repeating weekly, so the weekday buttons show.
    const weeklyScheduleNode: ScheduleTriggerNodeModel = {
        ...unsavedScheduleNode,
        data: { ...unsavedScheduleNode.data, intervalUnit: 'weeks' },
    };

    function open(flowActions: ActionCode[]) {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                // Never called: the node has no backendId.
                { provide: FlowsApiService, useValue: { getScheduleTriggerNode: vi.fn() } },
                { provide: ToastService, useValue: { info: vi.fn() } },
            ],
        });
        grantPermissions({ [ResourceCode.Flows]: flowActions });
        const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', weeklyScheduleNode);
        fixture.detectChanges();
        return fixture;
    }

    function element(fixture: ReturnType<typeof open>, selector: string): HTMLElement | null {
        return fixture.nativeElement.querySelector(selector);
    }

    /** The weekday buttons show only a letter; the full day name is their accessible name. */
    function mondayButton(fixture: ReturnType<typeof open>): HTMLElement {
        return element(fixture, 'button[aria-label="Monday"]')!;
    }

    function clickMonday(fixture: ReturnType<typeof open>): void {
        mondayButton(fixture).click();
        fixture.detectChanges();
    }

    it('is editable for a user who may update and run flows', () => {
        const fixture = open(FLOW_ACTIONS_WITH_USE);

        expect(element(fixture, 'app-custom-input input')).not.toBeNull();
        expect(element(fixture, 'app-radio-button')).not.toBeNull();
        expect((element(fixture, '[aria-label="Monday"]') as HTMLButtonElement).disabled).toBe(false);
        clickMonday(fixture);
        expect(mondayButton(fixture).classList).toContain('round-btn--active');
        expect(mondayButton(fixture).getAttribute('aria-pressed')).toBe('true');
        fixture.destroy();
    });

    it('is read-only without Flows:Use: values shown as text, weekdays cannot be toggled, nothing saved', () => {
        const fixture = open(FLOW_ACTIONS_WITHOUT_USE);

        expect(element(fixture, 'app-custom-input input')).toBeNull();
        expect(element(fixture, 'app-custom-input .readonly-value')!.textContent).toContain('Schedule #1');
        expect(element(fixture, 'app-radio-button')).toBeNull();
        // The day buttons are disabled and faded like the Active toggle, so they read as not interactive.
        const monday = element(fixture, '[aria-label="Monday"]') as HTMLButtonElement;
        expect(monday.disabled).toBe(true);
        expect(monday.classList).toContain('round-btn--disabled');
        clickMonday(fixture);
        expect(mondayButton(fixture).classList).not.toContain('round-btn--active');
        expect(mondayButton(fixture).getAttribute('aria-pressed')).toBe('false');
        // What the panel shell and the canvas take on close, Ctrl+S and a full save.
        expect(fixture.componentInstance.onSave()).toBeNull();
        expect(fixture.componentInstance.captureForValidation()).toBeNull();
        fixture.destroy();
    });
});

describe('ScheduleTriggerNodePanelComponent refresh from the backend', () => {
    afterEach(() => vi.useRealTimers());

    it('moves the saved baseline with a polled is_active, so a user without Flows:Use can still save', () => {
        vi.useFakeTimers();
        const [storedSchedule] = liveGraph.schedule_trigger_node_list;
        // The schedule ran its last time between the panel opening and the next poll: the backend turned it off.
        const finishedSchedule = { ...storedSchedule, is_active: false, current_runs: storedSchedule.current_runs + 1 };
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ToastService, useValue: { info: vi.fn() } },
            ],
        });
        grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITHOUT_USE });
        const httpMock = TestBed.inject(HttpTestingController);
        const scheduleUrl = (request: { url: string }): boolean =>
            request.url.endsWith(`schedule-trigger-nodes/${storedSchedule.id}/`);
        const flowService = TestBed.inject(FlowService);
        const loadedFlow = buildFlowModelFromGraphDto(liveGraph);
        flowService.setFlow(loadedFlow);
        TestBed.inject(SavedFlowStateService).setSavedFlow(cloneFlowState(loadedFlow));
        // The flows page's part: its saved graph (the save diff's baseline) follows each runtime update.
        let savedGraph: GraphDto = liveGraph;
        TestBed.inject(ScheduleTriggerRuntimeService).updates$.subscribe(({ backendId, state }) => {
            savedGraph = withGraphScheduleTriggerRuntimeState(savedGraph, backendId, state);
        });
        const scheduleNode = loadedFlow.nodes.find(
            (node): node is ScheduleTriggerNodeModel => node.type === NodeType.SCHEDULE_TRIGGER
        )!;
        expect(scheduleNode.data.isActive).toBe(true);

        const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', scheduleNode);
        fixture.detectChanges();
        httpMock.expectOne(scheduleUrl).flush(storedSchedule);
        // The poll after the panel's first read of the node (an active schedule with no next run: 1 s).
        vi.advanceTimersByTime(1_000);
        httpMock.expectOne(scheduleUrl).flush(finishedSchedule);

        const canvasNode = flowService.nodes().find((node) => node.id === scheduleNode.id) as ScheduleTriggerNodeModel;
        expect(canvasNode.data.isActive).toBe(false);
        const savedNode = TestBed.inject(SavedFlowStateService).savedNode(scheduleNode.id) as ScheduleTriggerNodeModel;
        expect(savedNode.data.isActive).toBe(false);

        const nodeDiff = getNodeDiff(buildFlowModelFromGraphDto(savedGraph), flowService.getFlowState());
        expect(nodeDiff.scheduleNodes.toUpdate).toEqual([]);
        // What the flows page checks before saving for a user without Flows:Use.
        expect(hasTriggerNodeWrites(nodeDiff)).toBe(false);
        fixture.destroy();
    });
});

describe('ScheduleTriggerNodePanelComponent missed run warning', () => {
    const MISSED_RUN_TEXT =
        'Scheduled run on 14.10.2026 at 09:00 was missed — the scheduler service was unavailable. ' +
        'The schedule was switched off.';

    function textOf(element: Element): string {
        return (element.textContent ?? '').replace(/\s+/g, ' ').trim();
    }

    function missedRunWarnings(fixture: { nativeElement: HTMLElement }): string[] {
        return Array.from(fixture.nativeElement.querySelectorAll('app-warning-note'))
            .map(textOf)
            .filter((text) => text.includes('was missed'));
    }

    function nextRunText(fixture: { nativeElement: HTMLElement }): string {
        return textOf(fixture.nativeElement.querySelector('.next-run-value')!);
    }

    describe('from the node the panel opens with', () => {
        function open(missedRunAt: string | null) {
            TestBed.configureTestingModule({
                providers: [
                    provideHttpClient(),
                    // Never called: the node has no backendId.
                    { provide: FlowsApiService, useValue: { getScheduleTriggerNode: vi.fn() } },
                ],
            });
            grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE });
            const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
            fixture.componentRef.setInput('node', {
                ...unsavedScheduleNode,
                data: { ...unsavedScheduleNode.data, isActive: false, nextRunDateTime: null, missedRunAt },
            });
            fixture.detectChanges();
            return fixture;
        }

        it('says which run was missed, dated as "Next run" is, while "Next run" shows no time', () => {
            const fixture = open('2026-10-14T09:00:00');

            expect(missedRunWarnings(fixture)).toEqual([MISSED_RUN_TEXT]);
            expect(nextRunText(fixture)).toBe('—');
            fixture.destroy();
        });

        it('shows no warning when no run was missed', () => {
            const fixture = open(null);

            expect(missedRunWarnings(fixture)).toEqual([]);
            expect(nextRunText(fixture)).toBe('—');
            fixture.destroy();
        });
    });

    describe('from the node read back from the backend', () => {
        const [storedSchedule] = liveGraph.schedule_trigger_node_list;
        const scheduleUrl = (request: { url: string }): boolean =>
            request.url.endsWith(`schedule-trigger-nodes/${storedSchedule.id}/`);

        function withMissedRunAt(missedRunAt: string | null) {
            return {
                ...storedSchedule,
                is_active: missedRunAt === null && storedSchedule.is_active,
                schedule: { ...storedSchedule.schedule!, next_run_date_time: null, missed_run_at: missedRunAt },
            };
        }

        function openAndReadBack(loadedMissedRunAt: string | null, readBackMissedRunAt: string | null) {
            TestBed.configureTestingModule({
                providers: [
                    provideHttpClient(),
                    provideHttpClientTesting(),
                    { provide: ToastService, useValue: { info: vi.fn() } },
                ],
            });
            grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE });
            const loadedFlow = buildFlowModelFromGraphDto({
                ...liveGraph,
                schedule_trigger_node_list: [withMissedRunAt(loadedMissedRunAt)],
            });
            TestBed.inject(FlowService).setFlow(loadedFlow);
            TestBed.inject(SavedFlowStateService).setSavedFlow(cloneFlowState(loadedFlow));
            const scheduleNode = loadedFlow.nodes.find(
                (node): node is ScheduleTriggerNodeModel => node.type === NodeType.SCHEDULE_TRIGGER
            )!;

            const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
            fixture.componentRef.setInput('node', scheduleNode);
            fixture.detectChanges();
            const shownBeforeReadBack = missedRunWarnings(fixture);
            TestBed.inject(HttpTestingController).expectOne(scheduleUrl).flush(withMissedRunAt(readBackMissedRunAt));
            fixture.detectChanges();
            return { fixture, shownBeforeReadBack };
        }

        it('hides the warning once the backend no longer reports the missed run', () => {
            const { fixture, shownBeforeReadBack } = openAndReadBack('2026-10-14T09:00:00', null);

            expect(shownBeforeReadBack).toEqual([MISSED_RUN_TEXT]);
            expect(missedRunWarnings(fixture)).toEqual([]);
            fixture.destroy();
        });

        it('shows the warning when the backend reports a run missed since the flow was loaded', () => {
            const { fixture, shownBeforeReadBack } = openAndReadBack(null, '2026-10-14T09:00:00');

            expect(shownBeforeReadBack).toEqual([]);
            expect(missedRunWarnings(fixture)).toEqual([MISSED_RUN_TEXT]);
            expect(nextRunText(fixture)).toBe('—');
            fixture.destroy();
        });
    });
});

describe('ScheduleTriggerNodePanelComponent repeat interval limits', () => {
    type Fixture = ComponentFixture<ScheduleTriggerNodePanelComponent>;

    let toastError: ReturnType<typeof vi.fn>;

    /** A new node by default; `saved` gives it a backendId, as a node loaded from the backend has. */
    function open(
        intervalEvery: number,
        intervalUnit: ScheduleIntervalUnit,
        { isActive = true, saved = false }: { isActive?: boolean; saved?: boolean } = {}
    ): Fixture {
        toastError = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                // The refresh of a saved node never answers: the panel keeps the node it was given.
                { provide: FlowsApiService, useValue: { getScheduleTriggerNode: vi.fn(() => NEVER) } },
                { provide: ToastService, useValue: { info: vi.fn(), error: toastError } },
            ],
        });
        grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE });
        const fixture = TestBed.createComponent(ScheduleTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', {
            ...unsavedScheduleNode,
            backendId: saved ? 7 : null,
            data: { ...unsavedScheduleNode.data, intervalEvery, intervalUnit, isActive },
        });
        fixture.detectChanges();
        return fixture;
    }

    function repeatEveryInput(fixture: Fixture): HTMLInputElement {
        return fixture.nativeElement.querySelector('app-number-stepper input');
    }

    function stepperError(fixture: Fixture): string | null {
        const error = fixture.nativeElement.querySelector('app-number-stepper .number-stepper__error');
        return error ? error.textContent.trim() : null;
    }

    function type(fixture: Fixture, value: string): void {
        const input = repeatEveryInput(fixture);
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function decrease(fixture: Fixture): void {
        // The step buttons show on hover.
        fixture.nativeElement
            .querySelector('app-number-stepper .number-stepper__control')
            .dispatchEvent(new MouseEvent('mouseenter'));
        fixture.detectChanges();
        fixture.nativeElement.querySelector('app-number-stepper button[aria-label="Decrease"]').click();
        fixture.detectChanges();
    }

    function pickUnit(fixture: Fixture, unitName: string): void {
        fixture.nativeElement.querySelector('app-select[formcontrolname="repeat_unit"] .selector__btn').click();
        fixture.detectChanges();
        const option = Array.from(document.querySelectorAll<HTMLElement>('.selector__option')).find(
            (element) => element.textContent!.trim() === unitName
        )!;
        option.click();
        fixture.detectChanges();
    }

    function pickRunMode(fixture: Fixture, label: string): void {
        const element = fixture.nativeElement as HTMLElement;
        Array.from(element.querySelectorAll<HTMLButtonElement>('app-radio-button .segmented__option'))
            .find((button) => button.textContent!.trim() === label)!
            .click();
        fixture.detectChanges();
    }

    function switchActive(fixture: Fixture): void {
        fixture.nativeElement.querySelector('app-toggle-switch input').click();
        fixture.detectChanges();
    }

    function blur(fixture: Fixture): void {
        repeatEveryInput(fixture).dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    // Typing past the limit stops at the most the backend schedules for that unit: once a year.
    it.each<[ScheduleIntervalUnit, string, number]>([
        ['seconds', '31536001', 31_536_000],
        ['minutes', '525601', 525_600],
        ['hours', '8761', 8_760],
        ['days', '366', 365],
        ['weeks', '53', 52],
        ['months', '13', 12],
    ])('caps "Repeat every" in %s: typing %s keeps %d', (unit, typed, expected) => {
        const fixture = open(1, unit);

        type(fixture, typed);

        expect(fixture.componentInstance.form.get('repeat_every')!.value).toBe(expected);
        expect(stepperError(fixture)).toBeNull();
        expect(fixture.componentInstance.onSave()?.data.intervalEvery).toBe(expected);
        fixture.destroy();
    });

    it('accepts a yearly run in months', () => {
        const fixture = open(12, 'months');

        expect(repeatEveryInput(fixture).value).toBe('12');
        expect(stepperError(fixture)).toBeNull();
        expect(fixture.componentInstance.captureForValidation()?.data.intervalEvery).toBe(12);
        expect(toastError).not.toHaveBeenCalled();
        fixture.destroy();
    });

    it('flags a stored 13 months with the maximum error and keeps the stored value', () => {
        const fixture = open(13, 'months', { isActive: false, saved: true });

        expect(stepperError(fixture)).toBe('Maximum value is 12');
        expect(fixture.componentInstance.form.get('repeat_every')!.value).toBe(13);
        fixture.destroy();
    });

    // The backend keeps an inactive node saved before the limit as it is, so it can be renamed or saved with its flow.
    it('saves an untouched inactive 13-month node saved before the limit, and a rename of it, with no toast', () => {
        const fixture = open(13, 'months', { isActive: false, saved: true });

        expect(fixture.componentInstance.captureForValidation()?.data.intervalEvery).toBe(13);

        fixture.componentInstance.form.get('node_name')!.setValue('Yearly report');

        expect(fixture.componentInstance.onSave()).toMatchObject({
            node_name: 'Yearly report',
            data: { intervalEvery: 13, intervalUnit: 'months', isActive: false },
        });
        expect(toastError).not.toHaveBeenCalled();
        fixture.destroy();
    });

    it('still saves that node after the run mode is switched away and back, as the interval stays the same', () => {
        const fixture = open(13, 'months', { isActive: false, saved: true });

        pickRunMode(fixture, 'Once');
        pickRunMode(fixture, 'Repeat');

        expect(fixture.componentInstance.captureForValidation()?.data.intervalEvery).toBe(13);
        expect(toastError).not.toHaveBeenCalled();
        fixture.destroy();
    });

    it.each<[string, boolean]>([
        ['switched on', true],
        ['never saved', false],
    ])('blocks the flow save of a 13-month node %s and says why', (_case, saved) => {
        const fixture = open(13, 'months', { isActive: false, saved });
        if (saved) switchActive(fixture);

        expect(fixture.componentInstance.onSave()).toBeNull();
        expect(fixture.componentInstance.captureForValidation()).toBeNull();
        expect(toastError).toHaveBeenCalledWith('Fix the highlighted fields in "Schedule #1" first.');
        fixture.destroy();
    });

    it.each<[string, (fixture: Fixture) => void, number]>([
        ['the decrease button', decrease, 12],
        ['leaving the field', blur, 12],
    ])('saves a 13-month node once %s brings it in range', (_case, bringInRange, expected) => {
        const fixture = open(13, 'months');

        bringInRange(fixture);

        expect(repeatEveryInput(fixture).value).toBe(String(expected));
        expect(stepperError(fixture)).toBeNull();
        expect(fixture.componentInstance.captureForValidation()?.data.intervalEvery).toBe(expected);
        expect(toastError).not.toHaveBeenCalled();
        fixture.destroy();
    });

    // The minimum keeps its exemption: an untouched legacy value goes to the backend, an edited one is blocked.
    it('saves an untouched 30-second node but blocks it once the interval is edited, saying why', () => {
        const fixture = open(30, 'seconds');

        expect(fixture.componentInstance.captureForValidation()?.data.intervalEvery).toBe(30);

        type(fixture, '45');

        expect(stepperError(fixture)).toBe('Minimum value is 60');
        expect(fixture.componentInstance.onSave()).toBeNull();
        expect(fixture.componentInstance.captureForValidation()).toBeNull();
        expect(toastError).toHaveBeenCalledWith('Fix the highlighted fields in "Schedule #1" first.');
        fixture.destroy();
    });

    it.each<[number, ScheduleIntervalUnit, string, ScheduleIntervalUnit, number]>([
        [365, 'days', 'Weeks', 'weeks', 52],
        [30, 'days', 'Months', 'months', 12],
        [600_000, 'seconds', 'Minutes', 'minutes', 525_600],
        [52, 'weeks', 'Days', 'days', 52],
    ])('switching %d %s to %s (%s) keeps %d', (every, fromUnit, unitName, toUnit, expected) => {
        const fixture = open(every, fromUnit);

        pickUnit(fixture, unitName);

        // The stepper groups thousands for display (525 600), so compare the digits.
        expect(repeatEveryInput(fixture).value.replace(/\D/g, '')).toBe(String(expected));
        expect(stepperError(fixture)).toBeNull();
        expect(fixture.componentInstance.onSave()?.data).toMatchObject({
            intervalEvery: expected,
            intervalUnit: toUnit,
        });
        fixture.destroy();
    });
});
