import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, Validators } from '@angular/forms';
import { NodeType, ResourceCode } from '@shared/models';

import { GraphDto } from '../../../../features/flows/models/graph.model';
import { FlowsApiService } from '../../../../features/flows/services/flows-api.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { provideLoadedExecutionTimeoutLimits } from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import {
    AgentNodeModel,
    EndNodeModel,
    NodeModel,
    PythonNodeModel,
    ScheduleTriggerNodeModel,
} from '../../../core/models/node.model';
import { BaseSidePanel } from '../../../core/models/node-panel.abstract';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { FlowService } from '../../../services/flow.service';
import { FlowFileAccessStore } from '../../../services/flow-file-access.store';
import { NodeAuthorshipStore } from '../../../services/node-authorship.store';
import { SidePanelService } from '../../../services/side-panel.service';
import { liveGraph } from '../../../utils/testing/live-graph.fixture';
import { FLOW_ACTIONS_WITHOUT_USE, grantPermissions } from '../../../utils/testing/permissions.fixture';
import { AgentNodePanelComponent } from '../agent-node-panel/agent-node-panel.component';
import { EndNodePanelComponent } from '../end-node-panel/end-node-panel.component';
import { AGENT_TASKS, liveNodeOfType } from '../node-panel-diff.testing';
import { PythonNodePanelComponent } from '../python-node-panel/python-node-panel.component';
import { ScheduleTriggerNodePanelComponent } from '../schedule-trigger-node-panel/schedule-trigger-node-panel.component';
import { NodePanelShellComponent } from './node-panel-shell.component';

// The End panel is the lightest real BaseSidePanel; its template (a JSON editor) is irrelevant
// here, so it is emptied. The shell itself is rendered for real.
const endNode: EndNodeModel = {
    id: 'end-1',
    backendId: null,
    nodeUuid: 'node-uuid-end-1',
    type: NodeType.END,
    node_name: '__end_node__',
    data: { output_map: { answer: 'variables.answer' } },
    position: { x: 0, y: 0 },
    ports: null,
    size: { width: 200, height: 100 },
    input_map: {},
    output_variable_path: null,
};

const editedEndNode: EndNodeModel = { ...endNode, data: { output_map: { changed: 'value' } } };

async function mount(isPreview: boolean): Promise<ComponentFixture<NodePanelShellComponent>> {
    TestBed.configureTestingModule({
        providers: [
            provideLoadedExecutionTimeoutLimits(),
            { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
            // A user who may edit flows: read-only below comes from the preview alone.
            { provide: PermissionsService, useValue: { can: () => true } },
            NodeAuthorshipStore,
        ],
    });
    TestBed.overrideComponent(EndNodePanelComponent, { set: { template: '', imports: [] } });
    TestBed.inject(FlowService).setFlow({ nodes: [endNode], connections: [], storageFilePermissions: [] });
    TestBed.inject(SidePanelService).setSelectedNodeId(endNode.id);

    const fixture = TestBed.createComponent(NodePanelShellComponent);
    fixture.componentRef.setInput('node', endNode);
    fixture.detectChanges();
    // The shell picks up the panel instance in a setTimeout(0) after the outlet renders.
    await new Promise((resolve) => setTimeout(resolve, 0));
    fixture.detectChanges();
    return fixture;
}

function panelOf(fixture: ComponentFixture<NodePanelShellComponent>): EndNodePanelComponent {
    return fixture.debugElement.query((element) => element.componentInstance instanceof EndNodePanelComponent)
        .componentInstance as EndNodePanelComponent;
}

describe('NodePanelShellComponent', () => {
    // jsdom has no ResizeObserver; the tooltip that shows only for a cut-short name needs one.
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => {
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    function press(init: KeyboardEventInit, target: EventTarget = window): void {
        target.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
    }
    const ESCAPE: KeyboardEventInit = { code: 'Escape', key: 'Escape' };
    const CTRL_S: KeyboardEventInit = { code: 'KeyS', key: 's', ctrlKey: true };

    /** Every node the shell hands on, saved or autosaved. */
    function emittedBy(fixture: ComponentFixture<NodePanelShellComponent>): NodeModel[] {
        const emitted: NodeModel[] = [];
        fixture.componentInstance.save.subscribe((node) => emitted.push(node));
        fixture.componentInstance.autosave.subscribe((node) => emitted.push(node));
        return emitted;
    }

    function selectedNodeId(): string | null {
        return TestBed.inject(SidePanelService).selectedNodeId();
    }

    /** An input inside the panel's body, in the document so key events bubble to the window. */
    function fieldInsidePanel(fixture: ComponentFixture<NodePanelShellComponent>): HTMLInputElement {
        document.body.appendChild(fixture.nativeElement);
        const field = document.createElement('input');
        (fixture.nativeElement as HTMLElement).querySelector('.panel-body')!.appendChild(field);
        return field;
    }

    /** An edit, then a field the panel cannot save: its form is invalid. */
    function editIntoInvalidForm(fixture: ComponentFixture<NodePanelShellComponent>): EndNodePanelComponent {
        const panel = panelOf(fixture);
        panel.onOutputMapChange('{"changed": "value"}');
        panel.form.addControl('required', new FormControl('', Validators.required));
        fixture.detectChanges();
        return panel;
    }

    it.each([
        { where: 'anywhere', inField: false },
        { where: 'in one of its fields', inField: true },
    ])('saves the edited node when Escape pressed $where closes the panel', async ({ inField }) => {
        const fixture = await mount(false);
        try {
            const emitted = emittedBy(fixture);
            panelOf(fixture).onOutputMapChange('{"changed": "value"}');
            fixture.detectChanges();

            press(ESCAPE, inField ? fieldInsidePanel(fixture) : window);

            expect(emitted).toEqual([editedEndNode]);
        } finally {
            (fixture.nativeElement as HTMLElement).remove();
        }
    });

    it.each([
        { mode: 'normal use', readOnly: false, focused: true },
        { mode: 'the tour locks it', readOnly: true, focused: false },
    ])('takes the focus when it opens a node in $mode', async ({ readOnly, focused }) => {
        const fixture = await mount(false);
        try {
            document.body.appendChild(fixture.nativeElement);
            (document.activeElement as HTMLElement | null)?.blur();
            fixture.componentRef.setInput('readOnly', readOnly);
            fixture.componentRef.setInput('node', { ...endNode, id: 'end-2' });
            fixture.detectChanges();

            const panel = fixture.nativeElement.querySelector('[data-test="node-panel"]');
            expect(document.activeElement === panel).toBe(focused);
        } finally {
            (fixture.nativeElement as HTMLElement).remove();
        }
    });

    it('saves the edited node and keeps the panel open on Ctrl+S', async () => {
        const fixture = await mount(false);
        const emitted = emittedBy(fixture);
        panelOf(fixture).onOutputMapChange('{"changed": "value"}');
        fixture.detectChanges();

        press(CTRL_S);

        expect(emitted).toEqual([editedEndNode]);
        expect(selectedNodeId()).toBe(endNode.id);
    });

    it('autosaves the edited node when the editor asks for an autosave', async () => {
        const fixture = await mount(false);
        const emitted = emittedBy(fixture);
        panelOf(fixture).onOutputMapChange('{"changed": "value"}');
        fixture.detectChanges();

        TestBed.inject(SidePanelService).triggerAutosave();
        fixture.detectChanges();

        expect(emitted).toEqual([editedEndNode]);
    });

    it('on close with invalid fields saves nothing and closes', async () => {
        const fixture = await mount(false);
        const emitted = emittedBy(fixture);
        vi.spyOn(TestBed.inject(ToastService), 'error').mockImplementation(() => undefined);
        editIntoInvalidForm(fixture);

        (fixture.nativeElement.querySelector('button[aria-label="Close"]') as HTMLButtonElement).click();

        expect(emitted).toEqual([]);
        expect(selectedNodeId()).toBeNull();
    });

    it('on Ctrl+S with invalid fields saves nothing and keeps the panel open with the edit', async () => {
        const fixture = await mount(false);
        const emitted = emittedBy(fixture);
        const panel = editIntoInvalidForm(fixture);

        press(CTRL_S);

        expect(emitted).toEqual([]);
        expect(selectedNodeId()).toBe(endNode.id);
        expect(panel.isDirty()).toBe(true);
    });

    it('header Save sends the edit once and refuses a second click while it is saving', async () => {
        const EDITED_CODE = 'def main(): return 1';
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideLoadedExecutionTimeoutLimits(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canEditSecrets: () => true, isActivePermissionsLoaded: () => true },
                },
                NodeAuthorshipStore,
            ],
        });
        // The Python panel has a Save of its own; its template is emptied, the shell header is real.
        TestBed.overrideComponent(PythonNodePanelComponent, { set: { template: '', imports: [] } });
        const node = liveNodeOfType(NodeType.PYTHON);
        TestBed.inject(FlowService).bindSavedGraph(signal<GraphDto>(liveGraph));
        TestBed.inject(FlowService).setFlow({ nodes: [node], connections: [], storageFilePermissions: [] });
        const sidePanel = TestBed.inject(SidePanelService);
        sidePanel.setSelectedNodeId(node.id);
        const fixture = TestBed.createComponent(NodePanelShellComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        await new Promise((resolve) => setTimeout(resolve, 0));
        fixture.detectChanges();
        const requested: string[] = [];
        // What the flows page does for a requested save: mark the node saving.
        sidePanel.saveNodeRequest$.subscribe((saved) => {
            requested.push((saved as PythonNodeModel).data.code);
            sidePanel.markNodeSaving(saved.id);
        });
        fixture.debugElement
            .query((element) => element.componentInstance instanceof PythonNodePanelComponent)
            .componentInstance.onPythonCodeChange(EDITED_CODE);
        fixture.detectChanges();
        const saveButton = (): HTMLButtonElement => fixture.nativeElement.querySelector('button[aria-label="Save"]');

        saveButton().click();
        fixture.detectChanges();
        saveButton().click();

        expect(requested).toEqual([EDITED_CODE]);
    });

    const lockablePython = (): NodeModel => liveNodeOfType(NodeType.PYTHON);
    // With an agent and tasks, so that the panel of an editable node would save it.
    const lockableAgent = (): NodeModel => {
        const agent = liveNodeOfType(NodeType.AGENT) as AgentNodeModel;
        return { ...agent, data: { ...agent.data, agent_definition: 2, tasks: AGENT_TASKS } };
    };

    it.each([
        { type: NodeType.PYTHON, summaryNodeType: 'python_node', node: lockablePython, summaryArrives: 'before' },
        { type: NodeType.AGENT, summaryNodeType: 'agent_node', node: lockableAgent, summaryArrives: 'before' },
        // The lock changes while the panel is open (the summary is loaded again after each save).
        { type: NodeType.PYTHON, summaryNodeType: 'python_node', node: lockablePython, summaryArrives: 'after' },
    ])(
        'shows a saved $type node that uses files the reader does not hold in full read-only, with the lock banner, and saves nothing: summary $summaryArrives the panel opens',
        async ({ summaryNodeType, node: makeNode, summaryArrives }) => {
            TestBed.configureTestingModule({
                providers: [
                    provideHttpClient(),
                    provideHttpClientTesting(),
                    provideLoadedExecutionTimeoutLimits(),
                    { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                    // A user who may edit flows: the lock below comes from the node's files alone.
                    {
                        provide: PermissionsService,
                        useValue: {
                            can: () => true,
                            canEditSecrets: () => true,
                            isActivePermissionsLoaded: () => true,
                        },
                    },
                    NodeAuthorshipStore,
                ],
            });
            TestBed.overrideComponent(PythonNodePanelComponent, { set: { template: '', imports: [] } });
            TestBed.overrideComponent(AgentNodePanelComponent, { set: { template: '', imports: [] } });
            const node = makeNode();
            TestBed.inject(FlowService).bindSavedGraph(signal<GraphDto>(liveGraph));
            TestBed.inject(FlowService).setFlow({ nodes: [node], connections: [], storageFilePermissions: [] });
            /** The server's summary of the saved flow, as the editor loads it on opening the flow and after a save. */
            const loadSummaryLockingTheNode = (): void => {
                TestBed.inject(FlowFileAccessStore).load(liveGraph.id);
                TestBed.inject(HttpTestingController)
                    .expectOne((request) => request.url.endsWith(`graphs/${liveGraph.id}/storage-access-summary/`))
                    .flush({
                        storage_file_permissions: [],
                        nodes: [
                            {
                                node_type: summaryNodeType,
                                id: node.backendId,
                                node_name: node.node_name,
                                is_file_access_locked: true,
                                surface_file_requests: [],
                            },
                        ],
                    });
            };
            if (summaryArrives === 'before') loadSummaryLockingTheNode();
            vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
            TestBed.inject(SidePanelService).setSelectedNodeId(node.id);
            const fixture = TestBed.createComponent(NodePanelShellComponent);
            fixture.componentRef.setInput('node', node);
            fixture.detectChanges();
            await new Promise((resolve) => setTimeout(resolve, 0));
            fixture.detectChanges();
            if (summaryArrives === 'after') {
                loadSummaryLockingTheNode();
                fixture.detectChanges();
            }
            const panel = fixture.debugElement.query((element) => element.componentInstance instanceof BaseSidePanel)
                .componentInstance as BaseSidePanel<NodeModel>;

            expect({
                bannerShown: ((fixture.nativeElement as HTMLElement).textContent ?? '').includes(
                    "You can't edit this node: it uses files your role doesn't have full access to."
                ),
                formDisabled: panel.form.disabled,
                saved: panel.onSave(),
                savedSilently: panel.onSaveSilently(),
            }).toEqual({ bannerShown: true, formDisabled: true, saved: null, savedSilently: null });
        }
    );

    it('saves nothing in a version preview, whether autosaved, Ctrl+S or closed', async () => {
        const fixture = await mount(true);
        const panel = panelOf(fixture);
        const emitted = emittedBy(fixture);
        const sidePanel = TestBed.inject(SidePanelService);

        expect(panel.form.disabled).toBe(true);
        // Even with a pending edit (from a widget outside the form) nothing is saved.
        panel.onOutputMapChange('{"changed": "value"}');
        fixture.detectChanges();
        sidePanel.triggerAutosave();
        fixture.detectChanges();
        press(CTRL_S);
        press(ESCAPE);

        expect(sidePanel.selectedNodeId()).toBeNull();
        expect(emitted).toEqual([]);
    });

    it('saves no trigger node for a user who may update but not run flows', async () => {
        const scheduleNode: ScheduleTriggerNodeModel = {
            id: 'schedule-1',
            backendId: null,
            nodeUuid: 'node-uuid-schedule-1',
            type: NodeType.SCHEDULE_TRIGGER,
            node_name: 'Schedule #1',
            data: {
                isActive: false,
                runMode: 'once',
                startDateTime: '2026-07-01T12:00:00',
                intervalEvery: null,
                intervalUnit: null,
                weekdays: [],
                endType: 'never',
                endDateTime: null,
                maxRuns: null,
                timezone: 'UTC',
                nextRunDateTime: null,
            },
            position: { x: 0, y: 0 },
            ports: null,
            size: { width: 200, height: 100 },
            input_map: {},
            output_variable_path: null,
        };
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                // Never called: the node has no backendId.
                { provide: FlowsApiService, useValue: { getScheduleTriggerNode: vi.fn() } },
                NodeAuthorshipStore,
            ],
        });
        TestBed.overrideComponent(ScheduleTriggerNodePanelComponent, { set: { template: '', imports: [] } });
        grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITHOUT_USE });
        TestBed.inject(FlowService).setFlow({ nodes: [scheduleNode], connections: [], storageFilePermissions: [] });
        const sidePanel = TestBed.inject(SidePanelService);
        sidePanel.setSelectedNodeId(scheduleNode.id);
        const fixture = TestBed.createComponent(NodePanelShellComponent);
        fixture.componentRef.setInput('node', scheduleNode);
        fixture.detectChanges();
        await new Promise((resolve) => setTimeout(resolve, 0));
        fixture.detectChanges();
        const emitted = emittedBy(fixture);
        // A pending schedule edit (Use taken away while the panel was open), so there would be something to save.
        fixture.debugElement
            .query((element) => element.componentInstance instanceof ScheduleTriggerNodePanelComponent)
            .componentInstance.scheduleDirty.set(true);
        fixture.detectChanges();

        sidePanel.triggerAutosave();
        press(CTRL_S);
        press(ESCAPE);

        expect(emitted).toEqual([]);
    });

    it('saves nothing for a trigger panel while switching to an editable node, which saves once open', async () => {
        const scheduleNode = {
            ...endNode,
            id: 'schedule-1',
            nodeUuid: 'node-uuid-schedule-1',
            type: NodeType.SCHEDULE_TRIGGER,
            node_name: 'Schedule #1',
            data: {
                isActive: false,
                runMode: 'once',
                startDateTime: '2026-07-01T12:00:00',
                intervalEvery: null,
                intervalUnit: null,
                weekdays: [],
                endType: 'never',
                endDateTime: null,
                maxRuns: null,
                timezone: 'UTC',
                nextRunDateTime: null,
            },
        } as unknown as ScheduleTriggerNodeModel;
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                // Never called: the node has no backendId.
                { provide: FlowsApiService, useValue: { getScheduleTriggerNode: vi.fn() } },
                NodeAuthorshipStore,
            ],
        });
        TestBed.overrideComponent(ScheduleTriggerNodePanelComponent, { set: { template: '', imports: [] } });
        TestBed.overrideComponent(EndNodePanelComponent, { set: { template: '', imports: [] } });
        grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITHOUT_USE });
        TestBed.inject(FlowService).setFlow({
            nodes: [scheduleNode, endNode],
            connections: [],
            storageFilePermissions: [],
        });
        TestBed.inject(SidePanelService).setSelectedNodeId(scheduleNode.id);
        const fixture = TestBed.createComponent(NodePanelShellComponent);
        fixture.componentRef.setInput('node', scheduleNode);
        fixture.detectChanges();
        await new Promise((resolve) => setTimeout(resolve, 0));
        fixture.detectChanges();
        // A pending schedule edit, so switching away would autosave the panel if it counted as editable.
        fixture.debugElement
            .query((element) => element.componentInstance instanceof ScheduleTriggerNodePanelComponent)
            .componentInstance.scheduleDirty.set(true);
        const emitted = emittedBy(fixture);

        // node() is the End node at once; the open panel stays the schedule trigger's until the next tick.
        fixture.componentRef.setInput('node', endNode);
        fixture.detectChanges();
        expect(emitted).toEqual([]);

        await new Promise((resolve) => setTimeout(resolve, 0));
        fixture.detectChanges();
        panelOf(fixture).onOutputMapChange('{"changed": "value"}');
        fixture.detectChanges();
        press(CTRL_S);

        expect(emitted).toEqual([editedEndNode]);
    });
});
