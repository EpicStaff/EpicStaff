import { Dialog } from '@angular/cdk/dialog';
import { Component, CUSTOM_ELEMENTS_SCHEMA, forwardRef, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ControlValueAccessor, NG_VALUE_ACCESSOR, ReactiveFormsModule } from '@angular/forms';
import { HiddenItemLockComponent } from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { NodeType } from '@shared/models';
import { of, Subject, throwError } from 'rxjs';

import { AgentDefinition } from '../../../../features/agent-definitions/models/agent-definition.model';
import { AgentDefinitionsApiService } from '../../../../features/agent-definitions/services/agent-definitions-api.service';
import { SurfacesApiService } from '../../../../features/agent-definitions/services/surfaces-api.service';
import { ToastService } from '../../../../services/notifications';
import { IfFlowEditableDirective } from '../../../core/directives/if-flow-editable.directive';
import { AgentNodeTaskUi } from '../../../core/models/agent-node.model';
import { AgentNodeModel } from '../../../core/models/node.model';
import { FlowReadOnlyService } from '../../../services/flow-readonly.service';
import { NodeSurfaceCombineApiService } from '../../../services/node-surface-combine-api.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { InputsYouCanUseComponent } from '../shared/inputs-you-can-use/inputs-you-can-use.component';
import { LocalSurfaceDialogService } from '../shared/local-surface-dialog/local-surface-dialog.service';
import { AgentNodePanelComponent } from './agent-node-panel.component';
import { AgentTasksTableComponent } from './agent-tasks-table/agent-tasks-table.component';

// Stands in for the form-bound shared controls so the real template renders without their dependencies.
@Component({
    selector: 'app-custom-input',
    template: '',
    providers: [{ provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => FormControlStubComponent), multi: true }],
})
class FormControlStubComponent implements ControlValueAccessor {
    writeValue(): void {}
    registerOnChange(): void {}
    registerOnTouched(): void {}
}

function task(tempId: string, instructions: string): AgentNodeTaskUi {
    return { tempId, name: tempId, instructions, output_schema: {}, contextRefs: [] };
}

function agentNode(id: string, tempIdPrefix = ''): AgentNodeModel {
    return {
        id,
        backendId: 1,
        nodeUuid: null,
        type: NodeType.AGENT,
        position: { x: 0, y: 0 },
        ports: null,
        node_name: 'Agent',
        size: { width: 0, height: 0 },
        input_map: { topic: 'variables.topic' },
        output_variable_path: null,
        data: {
            name: 'Agent',
            agent_definition: 1,
            surface_list: [],
            inline_surface: null,
            tasks: [task(`${tempIdPrefix}first`, 'alpha'), task(`${tempIdPrefix}second`, 'beta')],
        },
    };
}

function createCollapsedPanel(
    node: AgentNodeModel = agentNode('node-1'),
    agents: Partial<AgentDefinition>[] | Error = []
): ComponentFixture<AgentNodePanelComponent> {
    TestBed.configureTestingModule({
        providers: [
            {
                provide: AgentDefinitionsApiService,
                useValue: {
                    getAgentDefinitions: () => (agents instanceof Error ? throwError(() => agents) : of(agents)),
                },
            },
            { provide: SurfacesApiService, useValue: { getSurfaces: () => of([]) } },
            {
                provide: SidePanelService,
                useValue: {
                    graphSaved$: new Subject<void>(),
                    triggerAutosave: vi.fn(),
                    requestExpand: vi.fn(),
                    selectedNode: signal(null),
                },
            },
            {
                provide: FlowReadOnlyService,
                useValue: {
                    isReadOnly: signal(false),
                    isNodeTypeReadOnly: () => false,
                    isNodeReadOnly: () => false,
                    isNodeFileAccessLocked: () => false,
                },
            },
            { provide: ToastService, useValue: { warning: vi.fn(), error: vi.fn(), success: vi.fn() } },
            { provide: LocalSurfaceDialogService, useValue: { open: vi.fn() } },
            { provide: NodeSurfaceCombineApiService, useValue: {} },
            { provide: Dialog, useValue: { open: vi.fn() } },
        ],
    });
    // The real table and chip list are what the user clicks; the rest of the template is stubbed out.
    TestBed.overrideComponent(AgentNodePanelComponent, {
        set: {
            imports: [
                ReactiveFormsModule,
                FormControlStubComponent,
                AgentTasksTableComponent,
                InputsYouCanUseComponent,
                IfFlowEditableDirective,
                HasPermissionDirective,
                HiddenItemLockComponent,
            ],
            schemas: [CUSTOM_ELEMENTS_SCHEMA],
        },
    });
    const fixture = TestBed.createComponent(AgentNodePanelComponent);
    fixture.componentRef.setInput('node', node);
    fixture.detectChanges();
    return fixture;
}

function instructionsTextareas(fixture: ComponentFixture<AgentNodePanelComponent>): HTMLTextAreaElement[] {
    return Array.from(
        (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLTextAreaElement>('.att-cell--instructions textarea')
    );
}

function clickInputChip(fixture: ComponentFixture<AgentNodePanelComponent>, name: string): void {
    const root = fixture.nativeElement as HTMLElement;
    if (!root.querySelector('.inputs-chip-list')) {
        root.querySelector<HTMLButtonElement>('.inputs-list-toggle')!.click();
        fixture.detectChanges();
    }
    const chip = Array.from(root.querySelectorAll<HTMLElement>('.inputs-chip')).find(
        (element) => element.textContent?.trim() === name
    );
    chip!.click();
    fixture.detectChanges();
}

function instructionsOf(fixture: ComponentFixture<AgentNodePanelComponent>): string[] {
    return fixture.componentInstance.tasks().map((row) => row.instructions);
}

describe('AgentNodePanelComponent inserting an input into instructions (collapsed layout)', () => {
    // jsdom has no ResizeObserver; the panel's tooltips shown only for cut-short text need one.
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

    it('inserts into the task whose instructions cell was focused, at the caret', () => {
        const fixture = createCollapsedPanel();
        const secondTextarea = instructionsTextareas(fixture)[1];
        secondTextarea.focus();
        secondTextarea.setSelectionRange(2, 2);

        clickInputChip(fixture, 'topic');

        expect(instructionsOf(fixture)).toEqual(['alpha', 'be {topic}ta']);
    });

    it('falls back to the first task after the panel is reopened, until a cell is focused again', () => {
        const fixture = createCollapsedPanel();
        instructionsTextareas(fixture)[1].focus();

        // A different node with its own task ids: the rows are rebuilt, as when the panel is reopened.
        fixture.componentRef.setInput('node', agentNode('node-2', 'reopened-'));
        fixture.detectChanges();
        clickInputChip(fixture, 'topic');
        expect(instructionsOf(fixture)).toEqual(['alpha {topic}', 'beta']);

        const secondTextarea = instructionsTextareas(fixture)[1];
        secondTextarea.focus();
        secondTextarea.setSelectionRange(4, 4);
        clickInputChip(fixture, 'topic');

        expect(instructionsOf(fixture)).toEqual(['alpha {topic}', 'beta {topic}']);
    });
});

describe('AgentNodePanelComponent with an agent the user cannot see', () => {
    // The backend keeps the id of an agent the user can't view and names it in `reference_names`.
    const HIDDEN_AGENT_NODE: AgentNodeModel = {
        ...agentNode('node-hidden'),
        data: { ...agentNode('node-hidden').data, agent_definition: 9 },
        referenceNames: { agent_definition: 'Payroll agent' },
    };
    const VISIBLE_AGENTS: Partial<AgentDefinition>[] = [{ id: 2, name: 'Researcher', default_surfaces: [] }];
    const RESEARCHER_ITEM = {
        name: 'Researcher',
        value: 2,
        trailingActionIcon: 'arrow-up-right',
        trailingActionLabel: 'Open agent in new tab',
    };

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

    function agentTrigger(fixture: ComponentFixture<AgentNodePanelComponent>): { name: string; lock: string | null } {
        const trigger = (fixture.nativeElement as HTMLElement).querySelector('.dropdown-trigger')!;
        return {
            name: trigger.querySelector('.dropdown-trigger__label')!.textContent!.trim(),
            lock: trigger.querySelector('[role="img"]')?.getAttribute('aria-label') ?? null,
        };
    }

    it('shows the saved agent by name, locked, and lists it as an option that cannot be picked', () => {
        const fixture = createCollapsedPanel(HIDDEN_AGENT_NODE, VISIBLE_AGENTS);

        expect(agentTrigger(fixture)).toEqual({
            name: 'Payroll agent',
            lock: "You don't have access to this agent",
        });
        expect(fixture.componentInstance.agentItems()).toEqual([
            RESEARCHER_ITEM,
            {
                name: 'Payroll agent',
                value: 9,
                icon: 'lock',
                disabled: true,
                tip: "You don't have access to this agent",
            },
        ]);
    });

    it('saves the hidden agent unchanged', () => {
        const fixture = createCollapsedPanel(HIDDEN_AGENT_NODE, VISIBLE_AGENTS);

        expect(fixture.componentInstance.onSave()!.data.agent_definition).toBe(9);
    });

    it('shows no lock when the agents failed to load: the agent may well be one the user can see', () => {
        const fixture = createCollapsedPanel(HIDDEN_AGENT_NODE, new Error('agents failed to load'));

        expect(agentTrigger(fixture).lock).toBeNull();
        expect(fixture.componentInstance.agentItems()).toEqual([]);
        expect(fixture.componentInstance.onSave()!.data.agent_definition).toBe(9);
    });

    it('keeps the name of the hidden agent only for that agent: a node re-pointed to another agent no longer names it', () => {
        // The loaded lists of the canvas may predate the picked agent; a name left on the node would make it read as
        // the hidden agent's, locking a node the user may copy and move.
        const fixture = createCollapsedPanel(HIDDEN_AGENT_NODE, [...VISIBLE_AGENTS, { id: 10, name: 'Made just now' }]);
        const panel = fixture.componentInstance;

        expect(panel.onSave()!.referenceNames).toEqual({ agent_definition: 'Payroll agent' });
        panel.onAgentSelectionChange([10]);

        expect(panel.onSave()!.referenceNames).toEqual({});
    });

    it('replaces it with a picked agent, after which it is no longer offered', () => {
        const fixture = createCollapsedPanel(HIDDEN_AGENT_NODE, VISIBLE_AGENTS);
        const panel = fixture.componentInstance;

        panel.onAgentSelectionChange([2]);
        const saved = panel.onSave()!;
        fixture.componentRef.setInput('node', saved);
        fixture.detectChanges();

        expect(saved.data.agent_definition).toBe(2);
        expect(agentTrigger(fixture)).toEqual({ name: 'Researcher', lock: null });
        expect(panel.agentItems()).toEqual([RESEARCHER_ITEM]);
    });
});
