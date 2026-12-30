import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { NO_ERRORS_SCHEMA, Type } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { JsonEditorComponent } from '@shared/components';
import { ActionCode, NodeType, ResourceCode } from '@shared/models';
import { MarkdownComponent } from 'ngx-markdown';

import { FlowModel } from '../../core/models/flow.model';
import { NodeModel } from '../../core/models/node.model';
import { BaseSidePanel } from '../../core/models/node-panel.abstract';
import { FlowService } from '../../services/flow.service';
import { buildBulkSavePayload, getNodeDiff } from '../../utils/save';
import { FLOW_ACTIONS_WITHOUT_USE, grantPermissions } from '../../utils/testing/permissions.fixture';
import { AgentNodePanelComponent } from './agent-node-panel/agent-node-panel.component';
import { agentNodeWithTasks, liveNodeOfType } from './node-panel-diff.testing';
import { TaskNodePanelComponent } from './task-node-panel/task-node-panel.component';

// A role may change flows and read agents but not read surfaces. The Agent and Task panels then hide the Surface
// field, as the Agents page hides its Surfaces section, and saving the node still sends the surfaces it holds.

interface PanelCase {
    panel: string;
    component: Type<BaseSidePanel<NodeModel>>;
    /** A node with one surface and a local surface. */
    node: () => NodeModel;
    payloadKey: string;
}

const PANELS: PanelCase[] = [
    {
        panel: 'Agent',
        component: AgentNodePanelComponent as Type<BaseSidePanel<NodeModel>>,
        node: () => agentNodeWithTasks(),
        payloadKey: 'agent_node_list',
    },
    {
        panel: 'Task',
        component: TaskNodePanelComponent as Type<BaseSidePanel<NodeModel>>,
        node: () => liveNodeOfType(NodeType.TASK),
        payloadKey: 'task_node_list',
    },
];

const WITHOUT_SURFACES_READ = {
    [ResourceCode.Flows]: FLOW_ACTIONS_WITHOUT_USE,
    [ResourceCode.Agents]: [ActionCode.Read],
};
const WITH_SURFACES_READ = { ...WITHOUT_SURFACES_READ, [ResourceCode.Surfaces]: [ActionCode.Read] };

/** The live editor (not a version preview) for a user with exactly `permissions` in the active org. */
function openPanel(
    { component, node }: PanelCase,
    permissions: Partial<Record<ResourceCode, ActionCode[]>>
): ComponentFixture<BaseSidePanel<NodeModel>> {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    // Monaco and the app's Markdown setup are not available here; their elements stay bare.
    TestBed.overrideComponent(component, {
        remove: { imports: [JsonEditorComponent, MarkdownComponent] },
        add: { schemas: [NO_ERRORS_SCHEMA] },
    });
    grantPermissions(permissions);
    const fixture = TestBed.createComponent(component);
    fixture.componentRef.setInput('node', node());
    fixture.detectChanges();
    return fixture;
}

function surfaceField(root: HTMLElement): { label: boolean; pickerAndSummary: boolean } {
    return {
        label: Array.from(root.querySelectorAll('label.field__label')).some(
            (element) => element.textContent?.trim() === 'Surface'
        ),
        pickerAndSummary: root.querySelector('.surface-row') !== null,
    };
}

function rename(fixture: ComponentFixture<unknown>, name: string): void {
    const input = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
        'app-custom-input[formcontrolname="node_name"] input'
    )!;
    input.value = name;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

describe('Agent and Task panels: the Surface field and the surfaces read permission', () => {
    // jsdom has no ResizeObserver; the panels' tooltips shown only for cut-short text need one.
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

    it.each(PANELS)(
        "$panel: hides the field without surfaces read and still saves the node's surfaces",
        (panelCase) => {
            const stored = panelCase.node();
            const fixture = openPanel(panelCase, WITHOUT_SURFACES_READ);
            expect(surfaceField(fixture.nativeElement)).toEqual({ label: false, pickerAndSummary: false });

            rename(fixture, 'Renamed');
            const saved = fixture.componentInstance.onSave()!;

            const previous = { nodes: [stored], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
            const current = { nodes: [saved], connections: [], storageFilePermissions: [] } as unknown as FlowModel;
            const payload = buildBulkSavePayload(
                1,
                getNodeDiff(previous, current),
                { toCreate: [], toDelete: [], toUpdate: [] },
                current,
                new Map(),
                1,
                previous
            );
            expect(payload[panelCase.payloadKey]).toEqual([
                expect.objectContaining({
                    node_name: 'Renamed',
                    surface_list: [51],
                    inline_surface: expect.objectContaining({ instructions: 'Be brief' }),
                }),
            ]);

            grantPermissions(WITH_SURFACES_READ);
            fixture.detectChanges();
            expect(surfaceField(fixture.nativeElement)).toEqual({ label: true, pickerAndSummary: true });
        }
    );
});

describe('Agent and Task panels: what the flow gives of what the surfaces ask', () => {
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

    /**
     * The node's surface 51, Finance, asks View and Edit on `finance/` and on two folders the reader can't view:
     * `salaries/` (its row reads as null) and `payroll/` (its id is not in the reader's storage tree); it asks View on
     * the root file `report.txt`. The unsaved flow lists `reports/` and a row the reader can't view, named `report.txt`:
     * it gives the agent nothing the reader may be shown.
     */
    function answerSurfacesAndFlowFiles(): void {
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            ...flowService.getFlowState(),
            storageFilePermissions: [
                { storage_file: 12, actions: ['list', 'read'], reference_names: { storage_file: 'reports/' } },
                { storage_file: null, actions: ['read'], reference_names: { storage_file: 'report.txt' } },
            ],
        });
        const asksViewAndEdit = { can_list: 'unset', can_view: 'allow', can_edit: 'allow', can_delete: 'unset' };
        const finance = {
            id: 51,
            org: 1,
            name: 'Finance',
            instructions: '',
            owner_agent: null,
            group: null,
            python_tools: [],
            mcp_tools: [],
            knowledge: [],
            storage_items: [
                { storage_file: 14, ...asksViewAndEdit, reference_names: { storage_file: 'finance/' } },
                { storage_file: null, ...asksViewAndEdit, reference_names: { storage_file: 'salaries/' } },
                { storage_file: 15, ...asksViewAndEdit, reference_names: { storage_file: 'payroll/' } },
                {
                    storage_file: 16,
                    ...asksViewAndEdit,
                    can_edit: 'unset',
                    reference_names: { storage_file: 'report.txt' },
                },
            ],
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
        };
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith('/surfaces/'))
            .flush({ count: 1, next: null, previous: null, results: [finance] });
    }

    /** The reader's storage tree, asked for once the surfaces are in: `finance/` and `report.txt`, not `payroll/`. */
    function answerStorageTree(): void {
        const folder = { type: 'folder', size: 0, modified: null, created_at: null, children: [] };
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url.endsWith('/tree/'))
            .flush({
                path: '',
                truncated: false,
                tree: {
                    ...folder,
                    id: null,
                    name: '',
                    path: '',
                    children: [
                        { ...folder, id: 14, name: 'finance', path: 'finance/' },
                        { ...folder, type: 'file', children: null, id: 16, name: 'report.txt', path: 'report.txt' },
                    ],
                },
            });
    }

    it.each(PANELS)(
        '$panel: counts under the Surface field the files the flow gives nothing of, collapsed, and never a file the reader cannot see',
        (panelCase) => {
            const fixture = openPanel(panelCase, WITH_SURFACES_READ);
            answerSurfacesAndFlowFiles();
            fixture.detectChanges();
            answerStorageTree();
            fixture.detectChanges();

            const root = fixture.nativeElement as HTMLElement;
            const text = (root.textContent ?? '').replace(/\s+/g, ' ');
            // finance/ and report.txt; salaries/ and payroll/ are neither counted nor named.
            expect(text).toContain('1 folder and 1 file: the agent gets less than its surfaces ask');
            expect(
                root.querySelector('app-surface-file-requests-note [aria-expanded]')?.getAttribute('aria-expanded')
            ).toBe('false');
            expect(text).not.toContain('salaries/');
            expect(text).not.toContain('payroll/');
        }
    );
});
