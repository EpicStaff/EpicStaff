import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { GraphDto } from '../../../../features/flows/models/graph.model';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { FlowModel } from '../../../core/models/flow.model';
import { NodeModel } from '../../../core/models/node.model';
import { CustomPortId } from '../../../core/models/port.model';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { FlowService } from '../../../services/flow.service';
import { createFlowConnection } from '../../../utils/connection.factory';
import { MapKeyChange } from '../../../utils/diff';
import { mapGraphDtoToFlowModel } from '../../../utils/load/map-graph-dto-to-flow-model';
import { getNodeDiff } from '../../../utils/save/diff';
import { buildBulkSavePayload } from '../../../utils/save/payload';
import { LIVE_AUTHORSHIP } from '../../../utils/testing/live-graph.fixture';
import { InputMapComponent } from '../../input-map/input-map.component';
import { HumanApprovalNodePanelComponent } from './human-approval-node-panel.component';

const FLOW_ID = 1;
const HUMAN_ID = 103;
const CANDIDATES = [
    { id: 5, name: 'Mia Member', email: 'mia@example.com' },
    { id: 6, name: 'Zoe Admin', email: 'zoe@example.com' },
    { id: 9, name: 'Liam Lee', email: 'liam@example.com' },
];

/** A second Human approval node, only there to be a route's target. */
const TARGET_ID = 104;

type HumanNodeFields = Partial<Record<'timeout_enabled' | 'timeout_seconds', unknown>>;

function humanNodeDto(id: number, name: string, listed: typeof CANDIDATES, fields: HumanNodeFields = {}) {
    return {
        ...LIVE_AUTHORSHIP,
        id,
        uuid: `00000000-0000-4000-8000-000000000${id}`,
        graph: FLOW_ID,
        node_number: id - HUMAN_ID + 1,
        node_name: name,
        created_at: '2026-01-01T00:00:00Z',
        metadata: {},
        input_map: {},
        output_variable_path: 'variables.approval',
        message: 'Approve the refund?',
        approver_user_ids: listed.map((member) => member.id),
        // Read-only, from the graph GET: the listed members' names for any reader of the flow.
        approvers: listed,
        timeout_enabled: false,
        timeout_seconds: null,
        approved_next_node_id: null,
        rejected_next_node_id: null,
        timeout_next_node_id: null,
        ...fields,
    };
}

/** The flow as the editor loads it: the Human approval node under test and the route target. */
function loadedFlow(listed: typeof CANDIDATES = [], fields: HumanNodeFields = {}): FlowModel {
    const graph = {
        id: FLOW_ID,
        uuid: 'graph-uuid',
        name: 'Refunds',
        description: '',
        save_version: 1,
        edge_list: [],
        human_approval_node_list: [
            humanNodeDto(HUMAN_ID, 'Refund approval', listed, fields),
            humanNodeDto(TARGET_ID, 'Ask the manager', [CANDIDATES[1]]),
        ],
    } as unknown as GraphDto;
    return mapGraphDtoToFlowModel(graph);
}

/** A stored Human approval node, loaded the way the editor loads it; no approvers unless given. */
function loadedHumanNode(listed: typeof CANDIDATES = [], fields: HumanNodeFields = {}): NodeModel {
    return loadedFlow(listed, fields).nodes.find((node) => node.backendId === HUMAN_ID)!;
}

// Stands in for the input map, whose own dependencies (sessions, code runs) are not under test here.
@Component({ selector: 'app-input-map', template: '' })
class InputMapStubComponent {
    readonly activeColor = input<string>();
    readonly readonly = input<boolean>();
    readonly rowChanges = input<readonly MapKeyChange[] | null>(null);
}

describe('HumanApprovalNodePanelComponent member picker', () => {
    let fixture: ComponentFixture<HumanApprovalNodePanelComponent>;
    let httpMock: HttpTestingController;

    /**
     * Opens the panel for a user whose role on flows lacks the `missing` actions; every other permission is held.
     * Without Flows:Update the flow is read-only; without Flows:Use the approvers cannot be changed.
     */
    function open(
        node: NodeModel,
        missing: ActionCode[] = [],
        options: { preview?: boolean } = {}
    ): HumanApprovalNodePanelComponent {
        const can = (resource: ResourceCode, action: ActionCode): boolean =>
            !(resource === ResourceCode.Flows && missing.includes(action));
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: FLOW_EDITOR_PREVIEW, useValue: options.preview ?? false },
                { provide: PermissionsService, useValue: { can, isActivePermissionsLoaded: () => true } },
            ],
        });
        TestBed.overrideComponent(HumanApprovalNodePanelComponent, {
            remove: { imports: [InputMapComponent] },
            add: { imports: [InputMapStubComponent] },
        });
        httpMock = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(HumanApprovalNodePanelComponent);
        fixture.componentRef.setInput('node', node);
        // The node panel shell passes the open flow's id to every panel as `graphId`.
        fixture.componentRef.setInput('graphId', FLOW_ID);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    /** Answers every pending candidates read, as the backend would for this flow. */
    function serveCandidates(): void {
        vi.advanceTimersByTime(1000);
        for (const read of httpMock.match((request) => request.url.includes('/approver-candidates/'))) {
            expect(read.request.url).toContain(`/api/graphs/${FLOW_ID}/approver-candidates/`);
            read.flush(CANDIDATES);
        }
        fixture.detectChanges();
    }

    /** Types into the picker's search and picks the member shown with `name`. */
    function pick(name: string): void {
        const search = fixture.nativeElement.querySelector('[data-testid="approver-search"]') as HTMLInputElement;
        search.value = name;
        search.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        serveCandidates();
        // The options may render in an overlay outside the panel; the innermost element showing the name is the option.
        const option = Array.from(document.body.querySelectorAll<HTMLElement>('*')).find(
            (element) =>
                element.textContent?.includes(name) &&
                !Array.from(element.children).some((child) => child.textContent?.includes(name)) &&
                !(element instanceof HTMLInputElement)
        );
        expect(option, `option ${name}`).toBeDefined();
        option!.click();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
        // jsdom has no ResizeObserver; the tooltips that show only for cut-short text need one.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
        document.querySelectorAll('.cdk-overlay-container').forEach((overlay) => overlay.remove());
    });

    function candidatesReads(): number {
        vi.advanceTimersByTime(1000);
        return httpMock.match((request) => request.url.includes('/approver-candidates/')).length;
    }

    function searchInput(): HTMLInputElement | null {
        return fixture.nativeElement.querySelector('[data-testid="approver-search"]') as HTMLInputElement | null;
    }

    it.each([
        // A viewer may lack the member list (it needs Flows:Update), and nothing can be picked anyway.
        ['in a read-only flow, without asking for candidates', [ActionCode.Update], 0],
        // The candidates need Flows:Use too; their 403 would make the forbidden interceptor reload the page.
        ['without Flows:Use, without asking for candidates', [ActionCode.Use], 0],
        ['in an editable flow, before the candidates answer', [], 1],
    ])('shows the listed members by name %s', (_case, missing, expectedReads) => {
        open(loadedHumanNode([CANDIDATES[0], CANDIDATES[2]]), missing);

        const shown = fixture.nativeElement.textContent as string;
        expect(shown).toContain('Mia Member');
        expect(shown).toContain('Liam Lee');
        expect(candidatesReads()).toBe(expectedReads);
    });

    it('keeps the approvers unchangeable without Flows:Use, while the message stays editable', () => {
        const panel = open(loadedHumanNode([CANDIDATES[0]]), [ActionCode.Use]);

        const search = searchInput();
        expect(search === null || search.disabled, 'approver search is disabled or absent').toBe(true);
        // Whatever the picker still renders (a remove control, say) changes nothing.
        fixture.nativeElement
            .querySelectorAll('[data-testid="approver-picker"] button')
            .forEach((button: HTMLButtonElement) => button.click());
        const message = fixture.nativeElement.querySelector('app-textarea textarea') as HTMLTextAreaElement;
        message.value = 'Approve the refund of 50 EUR?';
        message.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        const saved = panel.onSave()!;
        expect(saved.data).toEqual(
            expect.objectContaining({ approver_user_ids: [CANDIDATES[0].id], message: 'Approve the refund of 50 EUR?' })
        );
    });

    it.each([
        ['without Flows:Use in an editable flow', [ActionCode.Use], false, true],
        ['with Flows:Use', [], false, false],
        ['in a read-only flow', [ActionCode.Update, ActionCode.Use], false, false],
        ['in a version preview', [ActionCode.Use], true, false],
    ])('%s, the hint that approvers need run permission shows: %s', (_case, missing, preview, hintShown) => {
        open(loadedHumanNode([CANDIDATES[0]]), missing, { preview });

        const shown = fixture.nativeElement.textContent as string;
        expect(shown.includes('permission to run this flow')).toBe(hintShown);
    });

    // The hint asks for something the user can only do with an unlocked picker.
    it.each([
        ['in an editable flow with Flows:Use', [], false, true],
        ['without Flows:Use', [ActionCode.Use], false, false],
        ['in a read-only flow', [ActionCode.Update], false, false],
        ['in a version preview', [], true, false],
    ])('%s, whether a node with no approvers asks for one', (_case, missing, preview, hintShown) => {
        open(loadedHumanNode(), missing, { preview });

        const shown = fixture.nativeElement.textContent as string;
        expect(shown.includes('Add at least one approver')).toBe(hintShown);
    });

    it('saves the ids of the two picked members as the node approvers', () => {
        const loaded = loadedHumanNode();
        const panel = open(loaded);
        expect(fixture.nativeElement.querySelector('[data-testid="approver-picker"]')).not.toBeNull();
        serveCandidates();

        pick('Mia Member');
        pick('Zoe Admin');
        const saved = panel.onSave()!;

        const previous = { nodes: [loaded], connections: [] } as unknown as FlowModel;
        const current = { nodes: [saved], connections: [] } as unknown as FlowModel;
        const payload = buildBulkSavePayload(
            FLOW_ID,
            getNodeDiff(previous, current),
            { toCreate: [], toDelete: [], toUpdate: [] },
            current,
            new Map(),
            1
        );
        expect(payload['human_approval_node_list']).toEqual([
            expect.objectContaining({ id: HUMAN_ID, approver_user_ids: [5, 6] }),
        ]);
        // Approvers are members only: the save sends no external email approvers.
        const [sent] = payload['human_approval_node_list'] as Record<string, unknown>[];
        expect(sent).not.toHaveProperty('approver_emails');
    });

    /** The option list: the shared string list the panel marks with `data-testid="choices"`. */
    function optionList(): HTMLElement {
        const host = fixture.nativeElement.querySelector('[data-testid="choices"]') as HTMLElement | null;
        expect(host, 'option list').not.toBeNull();
        return host!;
    }

    function optionInputs(): HTMLInputElement[] {
        return Array.from(optionList().querySelectorAll<HTMLInputElement>('input[type="text"]'));
    }

    function switchToChoices(): void {
        const responseType = fixture.nativeElement.querySelector(
            '[data-testid="response-type"]'
        ) as HTMLSelectElement | null;
        expect(responseType, 'response type select').not.toBeNull();
        responseType!.value = 'choices';
        responseType!.dispatchEvent(new Event('change'));
        fixture.detectChanges();
    }

    function typeOption(index: number, text: string): void {
        const option = optionInputs()[index];
        option.value = text;
        option.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    it('saves the Choices form with its options in order, several answers allowed and one Answered output', () => {
        const panel = open(loadedHumanNode([CANDIDATES[0]]));

        switchToChoices();
        // A new Choices form starts with two empty option rows.
        expect(optionInputs().map((option) => option.value)).toEqual(['', '']);
        optionList().querySelector<HTMLButtonElement>('.string-list__add-btn')!.click();
        fixture.detectChanges();
        expect(optionInputs()).toHaveLength(3);
        ['Refund in full', 'Refund half', 'Store credit'].forEach((text, index) => typeOption(index, text));

        const allowSeveral = fixture.nativeElement.querySelector(
            '[data-testid="allow-multiple-choices"]'
        ) as HTMLInputElement;
        expect(allowSeveral.checked).toBe(false);
        allowSeveral.click();
        fixture.detectChanges();

        const saved = panel.onSave()!;
        expect(saved.data).toEqual(
            expect.objectContaining({
                response_type: 'choices',
                choices: ['Refund in full', 'Refund half', 'Store credit'],
                allow_multiple_choices: true,
            })
        );
        expect((saved.ports ?? []).filter((port) => port.port_type === 'output').map((port) => port.role)).toEqual([
            'human-approval-answered',
        ]);
    });

    // The flow save refuses invalid options; the panel only points them out.
    it('saves a Choices form with one option and points out that it needs two', () => {
        const panel = open(loadedHumanNode([CANDIDATES[0]]));

        switchToChoices();
        typeOption(0, '  Refund in full ');
        const saved = panel.onSave();
        fixture.detectChanges();

        expect(saved, 'saved node').not.toBeNull();
        expect(saved!.data).toEqual(expect.objectContaining({ response_type: 'choices', choices: ['Refund in full'] }));
        expect(fixture.nativeElement.textContent as string).toContain('at least 2 options');
    });

    const TIMEOUT_ROLE = 'human-approval-timeout';

    function timeoutToggle(): HTMLInputElement {
        const toggle = fixture.nativeElement.querySelector(
            '[data-testid="timeout-enabled"]'
        ) as HTMLInputElement | null;
        expect(toggle, 'Timeout toggle').not.toBeNull();
        return toggle!;
    }

    function outputRoles(node: NodeModel): string[] {
        return (node.ports ?? []).filter((port) => port.port_type === 'output').map((port) => port.role);
    }

    /** The node's entry in the flow save, built from the canvas as the editor builds it. */
    function savedHumanNode(previous: FlowModel, current: FlowModel): Record<string, unknown> {
        const payload = buildBulkSavePayload(
            FLOW_ID,
            getNodeDiff(previous, current),
            { toCreate: [], toDelete: [], toUpdate: [] },
            current,
            new Map(),
            1
        );
        const entries = payload['human_approval_node_list'] as Record<string, unknown>[];
        return entries.find((entry) => entry['id'] === HUMAN_ID)!;
    }

    it('adds the Timeout output when the timeout is on, and drops it, its connection and its settings when off', () => {
        const loaded = loadedFlow([CANDIDATES[0]]);
        const human = loaded.nodes.find((node) => node.backendId === HUMAN_ID)!;
        const target = loaded.nodes.find((node) => node.backendId === TARGET_ID)!;
        const panel = open(human);
        // The panel shell hands each saved node to the flow, as here.
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow(loaded);

        timeoutToggle().click();
        fixture.detectChanges();
        const turnedOn = panel.onSave()!;
        flowService.updateNode(turnedOn);

        expect(outputRoles(turnedOn)).toContain(TIMEOUT_ROLE);
        // Turning the timeout on starts with a 1 hour wait.
        expect(turnedOn.data).toEqual(expect.objectContaining({ timeout_enabled: true, timeout_seconds: 3600 }));
        flowService.addConnection(
            createFlowConnection(
                human.id,
                target.id,
                `${human.id}_${TIMEOUT_ROLE}` as CustomPortId,
                `${target.id}_human-approval-in` as CustomPortId
            )
        );
        expect(savedHumanNode(loaded, flowService.getFlowState())['timeout_next_node_id']).toBe(TARGET_ID);
        // As if the flow was saved now: turning the timeout off is a change from this state.
        const savedWithTimeout = flowService.getFlowState();

        timeoutToggle().click();
        fixture.detectChanges();
        const turnedOff = panel.onSave()!;
        flowService.updateNode(turnedOff);

        expect(outputRoles(turnedOff)).not.toContain(TIMEOUT_ROLE);
        expect(
            flowService.connections().filter((connection) => connection.sourcePortId === `${human.id}_${TIMEOUT_ROLE}`)
        ).toEqual([]);
        expect(savedHumanNode(savedWithTimeout, flowService.getFlowState())).toEqual(
            expect.objectContaining({ timeout_enabled: false, timeout_seconds: null, timeout_next_node_id: null })
        );
    });

    function waitFor(): { amount: HTMLInputElement; unit: HTMLSelectElement } {
        const amount = fixture.nativeElement.querySelector('[data-testid="timeout-amount"]') as HTMLInputElement | null;
        const unit = fixture.nativeElement.querySelector('[data-testid="timeout-unit"]') as HTMLSelectElement | null;
        expect(amount, 'Wait for amount').not.toBeNull();
        expect(unit, 'Wait for unit').not.toBeNull();
        return { amount: amount!, unit: unit! };
    }

    it.each([
        // The largest unit that divides the wait exactly.
        [5400, '90', 'minutes'],
        [7200, '2', 'hours'],
        [259200, '3', 'days'],
    ])('shows a stored wait of %i s as %s %s', (seconds, amount, unit) => {
        open(loadedHumanNode([CANDIDATES[0]], { timeout_enabled: true, timeout_seconds: seconds }));

        const shown = waitFor();
        expect([shown.amount.value, shown.unit.value]).toEqual([amount, unit]);
    });

    it('saves a wait of 3 days as 259200 seconds', () => {
        const panel = open(loadedHumanNode([CANDIDATES[0]], { timeout_enabled: true, timeout_seconds: 3600 }));
        const { amount, unit } = waitFor();

        unit.value = 'days';
        unit.dispatchEvent(new Event('change'));
        amount.value = '3';
        amount.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        expect(panel.onSave()!.data).toEqual(
            expect.objectContaining({ timeout_enabled: true, timeout_seconds: 259200 })
        );
    });
});
