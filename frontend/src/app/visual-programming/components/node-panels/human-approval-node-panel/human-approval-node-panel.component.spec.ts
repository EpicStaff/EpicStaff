import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { GraphDto } from '../../../../features/flows/models/graph.model';
import { GraphVersionSnapshot } from '../../../../features/flows/models/graph-version-preview.model';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { FlowModel } from '../../../core/models/flow.model';
import { HumanApprovalNodeModel, NodeModel } from '../../../core/models/node.model';
import { CustomPortId } from '../../../core/models/port.model';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { FlowService } from '../../../services/flow.service';
import { SavedFlowStateService } from '../../../services/saved-flow-state.service';
import { createFlowConnection } from '../../../utils/connection.factory';
import { MapKeyChange } from '../../../utils/diff';
import { mapGraphDtoToFlowModel } from '../../../utils/load/map-graph-dto-to-flow-model';
import { buildPreviewFlowModel } from '../../../utils/load/snapshot/map-snapshot-to-graph-dto';
import { getNodeDiff } from '../../../utils/save/diff';
import { buildBulkSavePayload } from '../../../utils/save/payload';
import { LIVE_AUTHORSHIP } from '../../../utils/testing/live-graph.fixture';
import { exported } from '../../../utils/testing/version-snapshot.fixture';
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

type HumanNodeFields = Partial<
    Record<
        | 'timeout_enabled'
        | 'timeout_seconds'
        | 'approvers'
        | 'response_type'
        | 'choices'
        | 'allow_multiple_choices'
        | 'allow_other_answer'
        | 'answered_next_node_id'
        | 'input_map',
        unknown
    >
>;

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
        // Read-only, from the graph GET: the listed members' names, only for a reader who may view members.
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

/**
 * The node as a version preview loads it from the stored snapshot, which lists the approvers by email only. The
 * preview sends `null` for each email to a reader who may not view members.
 */
function previewHumanNode(emails: (string | null)[]): NodeModel {
    const row: Record<string, unknown> = { ...humanNodeDto(HUMAN_ID, 'Refund approval', []) };
    delete row['approver_user_ids'];
    delete row['approvers'];
    const snapshot = {
        nodes: [exported('HumanApprovalNode', { ...row, approver_member_emails: emails })],
        edge_list: [],
    } as unknown as GraphVersionSnapshot;
    return buildPreviewFlowModel(snapshot, new Map(), []).flow.nodes.find(
        (node) => node.node_name === 'Refund approval'
    )!;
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
     * Opens the panel for a user whose role on flows lacks the `missing` actions; every other permission is held,
     * Members:Read too unless `canViewMembers` is false. Without Flows:Update the flow is read-only; without Flows:Use
     * or Members:Read the approvers cannot be changed.
     */
    function open(
        node: NodeModel,
        missing: ActionCode[] = [],
        options: { preview?: boolean; canViewMembers?: boolean } = {}
    ): HumanApprovalNodePanelComponent {
        const canViewMembers = options.canViewMembers ?? true;
        const can = (resource: ResourceCode, action: ActionCode): boolean => {
            if (resource === ResourceCode.Memberships && action === ActionCode.Read) return canViewMembers;
            return !(resource === ResourceCode.Flows && missing.includes(action));
        };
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

    /** Answers every pending candidates read, as the backend would for this flow. */
    function serveCandidates(): void {
        vi.advanceTimersByTime(1000);
        for (const read of httpMock.match((request) => request.url.includes('/approver-candidates/'))) {
            expect(read.request.url).toContain(`/api/graphs/${FLOW_ID}/approver-candidates/`);
            read.flush(CANDIDATES);
        }
        fixture.detectChanges();
    }

    function candidatesReads(): number {
        vi.advanceTimersByTime(1000);
        return httpMock.match((request) => request.url.includes('/approver-candidates/')).length;
    }

    /** The approvers dropdown's trigger: it shows how many members are listed. */
    function approversTrigger(): HTMLButtonElement {
        const trigger = fixture.nativeElement.querySelector(
            '[data-test="checklist-dropdown-trigger"]'
        ) as HTMLButtonElement | null;
        expect(trigger, 'approvers dropdown trigger').not.toBeNull();
        return trigger!;
    }

    /** A locked panel may show the count without a trigger; where there is one, a user may still click it. */
    function clickTriggerIfShown(): void {
        (
            fixture.nativeElement.querySelector('[data-test="checklist-dropdown-trigger"]') as HTMLElement | null
        )?.click();
    }

    /** The member rows of the open dropdown; its panel may render in an overlay outside the panel. */
    function approverOptions(): HTMLElement[] {
        return Array.from(document.querySelectorAll<HTMLElement>('[data-test="checklist-dropdown-option"]'));
    }

    /** Clicks the trigger, as a user opens the dropdown, and answers the candidates read it needs. */
    function openApprovers(): void {
        approversTrigger().click();
        fixture.detectChanges();
        serveCandidates();
    }

    /** Ticks or unticks the member row showing `name`. */
    function toggle(name: string): void {
        const option = approverOptions().find((row) => row.textContent!.includes(name));
        expect(option, `member row ${name}`).toBeDefined();
        option!.click();
        fixture.detectChanges();
    }

    /** Types in the open dropdown's search and lets the typing pause, so the members are searched. */
    function typeSearch(text: string): void {
        const search = document.querySelector('[data-test="checklist-dropdown-search"]') as HTMLInputElement | null;
        expect(search, 'dropdown search').not.toBeNull();
        search!.value = text;
        search!.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        vi.advanceTimersByTime(300);
    }

    function clickFooter(hook: 'save' | 'cancel' | 'clear-all'): void {
        const button = document.querySelector(`[data-test="checklist-dropdown-${hook}"]`) as HTMLElement | null;
        expect(button, `dropdown ${hook} button`).not.toBeNull();
        button!.click();
        fixture.detectChanges();
    }

    it('without Members:Read shows only how many members are listed, never opens and asks for no candidates', () => {
        // The graph GET leaves the names out for such a reader; the ids still come.
        open(loadedHumanNode([CANDIDATES[0], CANDIDATES[2]], { approvers: [] }), [], { canViewMembers: false });

        approversTrigger().click();
        fixture.detectChanges();

        expect(approversTrigger().textContent).toContain('2 users selected');
        expect(approverOptions()).toEqual([]);
        expect(candidatesReads()).toBe(0);
    });

    it.each([
        ['one approver, with Members:Read', [CANDIDATES[0]], true, ['Mia Member'], [], '1'],
        // The names are on the node here; the trigger must still keep them from a reader without Members:Read.
        ['one approver, without Members:Read', [CANDIDATES[0]], false, [], ['Mia Member'], '1'],
        ['two approvers, with Members:Read', [CANDIDATES[0], CANDIDATES[2]], true, [], ['Mia Member', 'Liam Lee'], '2'],
    ])(
        'the approvers trigger with %s shows a name only for one approver seen with Members:Read',
        (_case, listed, canViewMembers, shown, hidden, count) => {
            open(loadedHumanNode(listed), [], { canViewMembers });

            const text = approversTrigger().textContent!;
            shown.forEach((name) => expect(text).toContain(name));
            hidden.forEach((name) => expect(text).not.toContain(name));
            if (shown.length === 0) expect(text).toMatch(new RegExp(`\\b${count}\\b`));
        }
    );

    it.each([
        // A viewer may lack the member list (it needs Flows:Update), and nothing can be picked anyway.
        ['in a read-only flow', [ActionCode.Update], true],
        // The candidates need Flows:Use and Members:Read too; their 403 would make the forbidden interceptor reload
        // the page.
        ['without Flows:Use', [ActionCode.Use], true],
        ['without Members:Read', [], false],
    ])('asks for no candidates %s', (_case, missing, canViewMembers) => {
        open(loadedHumanNode([CANDIDATES[0], CANDIDATES[2]]), missing, { canViewMembers });

        clickTriggerIfShown();
        fixture.detectChanges();

        expect(candidatesReads()).toBe(0);
    });

    it.each([
        ['without Flows:Use', [ActionCode.Use], true],
        ['without Members:Read', [], false],
    ])('keeps the approvers unchangeable %s, while the message stays editable', (_case, missing, canViewMembers) => {
        const panel = open(loadedHumanNode([CANDIDATES[0]]), missing, { canViewMembers });

        // Whatever the dropdown still renders changes nothing.
        clickTriggerIfShown();
        fixture.detectChanges();
        approverOptions().forEach((option) => option.click());
        document
            .querySelectorAll<HTMLElement>('[data-test^="checklist-dropdown-"]')
            .forEach((control) => control.click());
        const message = fixture.nativeElement.querySelector(
            'app-variable-highlight-textarea textarea'
        ) as HTMLTextAreaElement;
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

    // The flow save checks approvers and message; the panel never holds the node back.
    it('saves the node with no approvers and an empty message', () => {
        const panel = open(loadedHumanNode());
        const message = fixture.nativeElement.querySelector(
            'app-variable-highlight-textarea textarea'
        ) as HTMLTextAreaElement;
        message.value = '';
        message.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        const saved = panel.onSave();

        expect(saved, 'saved node').not.toBeNull();
        expect(saved!.data).toEqual(expect.objectContaining({ approver_user_ids: [], message: '' }));
    });

    /** The "Inputs You Can Use" chip for the input map key `name`, or undefined where none is shown. */
    function inputChip(name: string): HTMLButtonElement | undefined {
        return Array.from(
            fixture.nativeElement.querySelectorAll('app-inputs-you-can-use button') as NodeListOf<HTMLButtonElement>
        ).find((chip) => chip.textContent!.trim() === name);
    }

    it('inserts an input map key into the Message as a {placeholder} when its chip is clicked, and saves it', () => {
        const loaded = loadedHumanNode([CANDIDATES[0]], { input_map: { order_id: 'variables.order.id' } });
        const panel = open(loaded);

        const chip = inputChip('order_id');
        expect(chip, 'order_id chip').toBeDefined();
        chip!.click();
        fixture.detectChanges();

        const saved = panel.onSave()!;
        expect(saved.data.message).toContain('{order_id}');
        const previous = { nodes: [loaded], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
        const current = { nodes: [saved], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
        expect(savedHumanNode(previous, current)['message']).toContain('{order_id}');
    });

    it('offers no input chips in a read-only flow', () => {
        open(loadedHumanNode([CANDIDATES[0]], { input_map: { order_id: 'variables.order.id' } }), [ActionCode.Update]);

        expect(inputChip('order_id')).toBeUndefined();
    });

    it('saves the ids of the two members ticked in the dropdown once Save changes is clicked', () => {
        const loaded = loadedHumanNode();
        const panel = open(loaded);

        openApprovers();
        toggle('Mia Member');
        toggle('Zoe Admin');
        clickFooter('save');
        const saved = panel.onSave()!;

        const previous = { nodes: [loaded], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
        const current = { nodes: [saved], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
        const payload = buildBulkSavePayload(
            FLOW_ID,
            getNodeDiff(previous, current),
            { toCreate: [], toDelete: [], toUpdate: [] },
            current,
            new Map(),
            1,
            previous
        );
        const [sent] = payload['human_approval_node_list'] as Record<string, unknown>[];
        expect(sent).toEqual(expect.objectContaining({ id: HUMAN_ID }));
        expect([...(sent['approver_user_ids'] as number[])].sort()).toEqual([5, 6]);
        // Approvers are members only: the save sends no external email approvers.
        expect(sent).not.toHaveProperty('approver_emails');
    });

    it('keeps the listed approvers when the ticks are dropped with Cancel', () => {
        const panel = open(loadedHumanNode([CANDIDATES[0]]));

        openApprovers();
        toggle('Mia Member');
        toggle('Liam Lee');
        clickFooter('cancel');

        expect(panel.onSave()!.data).toEqual(expect.objectContaining({ approver_user_ids: [CANDIDATES[0].id] }));
    });

    it('removes every listed approver through Clear all and Save changes', () => {
        const panel = open(loadedHumanNode([CANDIDATES[0], CANDIDATES[2]]));

        openApprovers();
        clickFooter('clear-all');
        clickFooter('save');

        expect(panel.onSave()!.data).toEqual(expect.objectContaining({ approver_user_ids: [] }));
    });

    /** A loaded node whose only listed member is no longer active, with one input map key. */
    function nodeWithoutActiveApprovers(): NodeModel {
        const loaded = loadedHumanNode([CANDIDATES[0]], {
            approvers: [],
            input_map: { order_id: 'variables.order.id' },
        });
        return {
            ...loaded,
            data: { ...(loaded as HumanApprovalNodeModel).data, has_active_approvers: false },
        } as NodeModel;
    }

    it('forgets that no approver is active once the approvers are changed', () => {
        const panel = open(nodeWithoutActiveApprovers());

        openApprovers();
        toggle('Zoe Admin');
        clickFooter('save');

        const saved = panel.onSave()!;
        expect(saved.data.approver_user_ids).toContain(6);
        expect(saved.data.has_active_approvers).toBeUndefined();
    });

    it('knows again that no approver is active once the approvers are set back to the saved ones', () => {
        const loaded = nodeWithoutActiveApprovers();
        const panel = open(loaded);
        TestBed.inject(SavedFlowStateService).setSavedFlow({
            nodes: [loaded],
            connections: [],
            storageFilePermissions: [],
        });

        openApprovers();
        toggle('Zoe Admin');
        clickFooter('save');
        // The panel shell hands the changed node back to the panel.
        fixture.componentRef.setInput('node', panel.onSave()!);
        fixture.detectChanges();
        openApprovers();
        toggle('Zoe Admin');
        clickFooter('save');

        expect(panel.onSave()!.data).toEqual(
            expect.objectContaining({ approver_user_ids: [CANDIDATES[0].id], has_active_approvers: false })
        );
    });

    it('still knows that no approver is active when only the message is changed', () => {
        const panel = open(nodeWithoutActiveApprovers());

        inputChip('order_id')!.click();
        fixture.detectChanges();

        const saved = panel.onSave()!;
        expect(saved.data.message).toContain('{order_id}');
        expect(saved.data).toHaveProperty('has_active_approvers', false);
    });

    it('saves a member ticked from a server search, and keeps listing them once the search is cleared', () => {
        const panel = open(loadedHumanNode());
        openApprovers();

        typeSearch('liam');
        const search = httpMock.expectOne(
            (request) => request.url.includes('/approver-candidates/') && request.params.get('search') === 'liam'
        );
        search.flush([CANDIDATES[2]]);
        fixture.detectChanges();
        toggle('Liam Lee');
        typeSearch('');
        for (const read of httpMock.match((request) => request.url.includes('/approver-candidates/'))) {
            expect(read.request.params.get('search')).toBeNull();
            // The first page of members, without Liam.
            read.flush([CANDIDATES[0], CANDIDATES[1]]);
        }
        fixture.detectChanges();

        expect(approverOptions().some((row) => row.textContent!.includes('Liam Lee'))).toBe(true);
        clickFooter('save');
        expect(panel.onSave()!.data).toEqual(expect.objectContaining({ approver_user_ids: [CANDIDATES[2].id] }));
    });

    it.each([
        [
            'in a read-only flow',
            () => open(loadedHumanNode([CANDIDATES[0], CANDIDATES[2]]), [ActionCode.Update]),
            [
                ['Mia Member', 'mia@example.com'],
                ['Liam Lee', 'liam@example.com'],
            ],
        ],
        [
            'in a version preview',
            () => open(previewHumanNode(['liam@example.com', 'mia@example.com']), [], { preview: true }),
            [['liam@example.com'], ['mia@example.com']],
        ],
    ])('with Members:Read %s lists the approvers without a way to change them', (_case, openPanel, expectedRows) => {
        openPanel();

        approversTrigger().click();
        fixture.detectChanges();

        const rows = approverOptions();
        expect(rows).toHaveLength(expectedRows.length);
        expectedRows.forEach((texts, index) =>
            texts.forEach((text) => expect(rows[index].textContent).toContain(text))
        );
        rows.forEach((row) => expect(row.querySelector('app-checkbox, input[type="checkbox"]')).toBeNull());
        for (const hook of ['save', 'cancel', 'clear-all']) {
            expect(document.querySelector(`[data-test="checklist-dropdown-${hook}"]`), hook).toBeNull();
        }
        expect(candidatesReads()).toBe(0);
    });

    it('in a version preview without Members:Read shows how many approvers there are and never opens', () => {
        open(previewHumanNode([null, null]), [], { preview: true, canViewMembers: false });

        approversTrigger().click();
        fixture.detectChanges();

        expect(approversTrigger().textContent).toContain('2 users selected');
        expect(approverOptions()).toEqual([]);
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

    /** Opens the Form dropdown and picks Choices, as a user would. */
    function switchToChoices(): void {
        const trigger = fixture.nativeElement.querySelector(
            '[data-testid="response-type"] .selector__btn'
        ) as HTMLElement | null;
        expect(trigger, 'Form dropdown').not.toBeNull();
        trigger!.click();
        fixture.detectChanges();
        const option = Array.from(document.querySelectorAll<HTMLElement>('.selector__option--exists')).find(
            (candidate) => candidate.textContent!.trim() === 'Choices'
        );
        expect(option, 'Choices option').toBeDefined();
        option!.click();
        fixture.detectChanges();
    }

    function typeOption(index: number, text: string): void {
        const option = optionInputs()[index];
        option.value = text;
        option.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** The "Allow other answer" checkbox, or null where the form has none. */
    function allowOtherCheckbox(): HTMLInputElement | null {
        return fixture.nativeElement.querySelector(
            '[data-testid="allow-other-answer"] input[type="checkbox"]'
        ) as HTMLInputElement | null;
    }

    it('saves the Choices form with its options in order, several answers and "Other" allowed and one Answered output', () => {
        const loaded = loadedHumanNode([CANDIDATES[0]]);
        const panel = open(loaded);
        // "Other" belongs to a Choices form only.
        expect(allowOtherCheckbox(), 'Allow other answer on a Boolean form').toBeNull();

        switchToChoices();
        // A new Choices form starts with two empty option rows.
        expect(optionInputs().map((option) => option.value)).toEqual(['', '']);
        optionList().querySelector<HTMLButtonElement>('.string-list__add-btn')!.click();
        fixture.detectChanges();
        expect(optionInputs()).toHaveLength(3);
        ['Refund in full', 'Refund half', 'Store credit'].forEach((text, index) => typeOption(index, text));

        const allowSeveral = fixture.nativeElement.querySelector(
            '[data-testid="allow-multiple-choices"] input[type="checkbox"]'
        ) as HTMLInputElement;
        expect(allowSeveral.checked).toBe(false);
        allowSeveral.click();
        fixture.detectChanges();
        const allowOther = allowOtherCheckbox();
        expect(allowOther, 'Allow other answer on a Choices form').not.toBeNull();
        expect(allowOther!.checked).toBe(false);
        allowOther!.click();
        fixture.detectChanges();

        const saved = panel.onSave()!;
        expect(saved.data).toEqual(
            expect.objectContaining({
                response_type: 'choices',
                choices: ['Refund in full', 'Refund half', 'Store credit'],
                allow_multiple_choices: true,
                allow_other_answer: true,
            })
        );
        expect((saved.ports ?? []).filter((port) => port.port_type === 'output').map((port) => port.role)).toEqual([
            'human-approval-answered',
        ]);
        const previous = { nodes: [loaded], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
        const current = { nodes: [saved], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
        expect(savedHumanNode(previous, current)).toEqual(
            expect.objectContaining({ response_type: 'choices', allow_other_answer: true })
        );
    });

    it('loads a Choices node that allows "Other" with the box ticked, and saves it unticked', () => {
        const loaded = loadedHumanNode([CANDIDATES[0]], {
            response_type: 'choices',
            choices: ['Refund in full', 'Store credit'],
            allow_multiple_choices: false,
            allow_other_answer: true,
            answered_next_node_id: null,
        });
        const panel = open(loaded);

        const allowOther = allowOtherCheckbox();
        expect(allowOther, 'Allow other answer').not.toBeNull();
        expect(allowOther!.checked).toBe(true);
        allowOther!.click();
        fixture.detectChanges();

        const saved = panel.onSave()!;
        const previous = { nodes: [loaded], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
        const current = { nodes: [saved], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
        expect(savedHumanNode(previous, current)).toEqual(
            expect.objectContaining({ response_type: 'choices', allow_other_answer: false })
        );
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

    type TimeoutUnitName = 'Forever' | 'Days' | 'Hours' | 'Minutes';

    function timeoutUnitTrigger(): HTMLElement {
        const trigger = fixture.nativeElement.querySelector(
            '[data-testid="timeout-unit"] [data-test="select-trigger"]'
        ) as HTMLElement | null;
        expect(trigger, 'Timeout unit').not.toBeNull();
        return trigger!;
    }

    /** Opens the Timeout unit dropdown and picks `unit`, as a user would. */
    function chooseTimeout(unit: TimeoutUnitName): void {
        timeoutUnitTrigger().click();
        fixture.detectChanges();
        // An option may carry a tip after its name ("Days Recommended").
        const option = Array.from(document.querySelectorAll<HTMLElement>('[data-test="select-option"]')).find(
            (candidate) => candidate.textContent!.trim().startsWith(unit)
        );
        expect(option, `Timeout ${unit}`).toBeDefined();
        option!.click();
        fixture.detectChanges();
    }

    function timeoutValue(): HTMLInputElement {
        const field = fixture.nativeElement.querySelector(
            '[data-testid="timeout-value"] input'
        ) as HTMLInputElement | null;
        expect(field, 'Timeout amount').not.toBeNull();
        return field!;
    }

    function typeTimeout(amount: string): void {
        const field = timeoutValue();
        field.value = amount;
        field.dispatchEvent(new Event('input'));
        fixture.detectChanges();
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
            1,
            previous
        );
        const entries = payload['human_approval_node_list'] as Record<string, unknown>[];
        return entries.find((entry) => entry['id'] === HUMAN_ID)!;
    }

    it('adds the Timeout output when a unit is picked, and drops it, its connection and its settings under Forever', () => {
        const loaded = loadedFlow([CANDIDATES[0]]);
        const human = loaded.nodes.find((node) => node.backendId === HUMAN_ID)!;
        const target = loaded.nodes.find((node) => node.backendId === TARGET_ID)!;
        const panel = open(human);
        // The panel shell hands each saved node to the flow, as here.
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow(loaded);

        chooseTimeout('Days');
        const turnedOn = panel.onSave()!;
        flowService.updateNode(turnedOn);

        expect(outputRoles(turnedOn)).toContain(TIMEOUT_ROLE);
        // Leaving Forever starts at 1 of the picked unit.
        expect(turnedOn.data).toEqual(expect.objectContaining({ timeout_enabled: true, timeout_seconds: 86400 }));
        flowService.addConnection(
            createFlowConnection(
                human.id,
                target.id,
                `${human.id}_${TIMEOUT_ROLE}` as CustomPortId,
                `${target.id}_human-approval-in` as CustomPortId
            )
        );
        expect(savedHumanNode(loaded, flowService.getFlowState())['timeout_next_node_id']).toBe(TARGET_ID);
        // As if the flow was saved now: going back to Forever is a change from this state.
        const savedWithTimeout = flowService.getFlowState();

        chooseTimeout('Forever');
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

    it.each([
        [5400, 'Minutes', '90'],
        [7200, 'Hours', '2'],
        [259200, 'Days', '3'],
    ])('shows a stored wait of %i s in its largest exact unit: %s, %s', (seconds, unit, amount) => {
        open(loadedHumanNode([CANDIDATES[0]], { timeout_enabled: true, timeout_seconds: seconds }));

        expect(timeoutUnitTrigger().textContent).toContain(unit);
        expect(timeoutValue().value).toBe(amount);
    });

    it('saves a wait of 3 days as 259200 seconds', () => {
        const panel = open(loadedHumanNode([CANDIDATES[0]]));

        chooseTimeout('Days');
        typeTimeout('3');

        expect(panel.onSave()!.data).toEqual(
            expect.objectContaining({ timeout_enabled: true, timeout_seconds: 259200 })
        );
    });

    // A new unit keeps the number, within the new unit's range of 1 to 30 days.
    it.each([
        ['Days', '3', 'Hours', '3', 10800],
        ['Hours', '500', 'Days', '30', 2592000],
    ])('turns %s %s into %s %s (%i s) when the unit changes', (fromUnit, typed, toUnit, shown, seconds) => {
        const panel = open(loadedHumanNode([CANDIDATES[0]]));

        chooseTimeout(fromUnit as TimeoutUnitName);
        typeTimeout(typed);
        chooseTimeout(toUnit as TimeoutUnitName);

        expect(timeoutValue().value).toBe(shown);
        expect(panel.onSave()!.data).toEqual(
            expect.objectContaining({ timeout_enabled: true, timeout_seconds: seconds })
        );
    });
});
