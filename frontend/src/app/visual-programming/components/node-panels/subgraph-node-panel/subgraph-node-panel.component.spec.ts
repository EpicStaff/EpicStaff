import { Component, input } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { of } from 'rxjs';

import { GetGraphLightRequest } from '../../../../features/flows/models/graph.model';
import { FlowsApiService } from '../../../../features/flows/services/flows-api.service';
import { FlowModel } from '../../../core/models/flow.model';
import { SubGraphNodeModel } from '../../../core/models/node.model';
import { FlowReadOnlyService } from '../../../services/flow-readonly.service';
import { MapKeyChange } from '../../../utils/diff';
import { mapSubGraphNodeToModel } from '../../../utils/load/nodes/subgraph-node.mapper';
import { getNodeDiff } from '../../../utils/save/diff';
import { buildBulkSavePayload } from '../../../utils/save/payload';
import { InputMapComponent } from '../../input-map/input-map.component';
import { SubGraphNodePanelComponent } from './subgraph-node-panel.component';

const FLOWS: GetGraphLightRequest[] = [
    { id: 7, uuid: 'invoices-uuid', name: 'Invoices', description: 'Sends invoices', tags: ['billing'] },
    { id: 8, uuid: 'refunds-uuid', name: 'Refunds', description: '', tags: [] },
];

// The backend nulls `subgraph` once the target flow is deleted; the loader then flags the node.
const BLOCKED_NODE: SubGraphNodeModel = {
    ...mapSubGraphNodeToModel({
        id: 21,
        uuid: '00000000-0000-4000-8000-000000000021',
        created_at: '2026-01-01T00:00:00Z',
        node_number: 2,
        node_name: 'Billing',
        graph: 1,
        subgraph: null,
        subgraph_detail: null,
        input_map: { invoice: 'variables.invoice' },
        output_variable_path: 'variables.result',
        metadata: {},
        created_by: null,
        last_edited_by: null,
        last_edited_at: null,
    }),
    isBlocked: true,
};

const ATTACHED_NODE: SubGraphNodeModel = {
    ...BLOCKED_NODE,
    id: 'attached-node',
    backendId: 22,
    data: { id: 8, uuid: 'refunds-uuid', name: 'Refunds', description: '', tags: [] },
    isBlocked: false,
};

// Stands in for the input map, whose own dependencies (sessions, code runs) are not under test here.
@Component({ selector: 'app-input-map', template: '' })
class InputMapStubComponent {
    readonly activeColor = input<string>();
    readonly readonly = input<boolean>();
    readonly rowChanges = input<readonly MapKeyChange[] | null>(null);
}

describe('SubGraphNodePanelComponent', () => {
    let fixture: ComponentFixture<SubGraphNodePanelComponent>;

    const element = (selector: string): HTMLElement | null => fixture.nativeElement.querySelector(selector);

    // The Selected Flow dropdown, driven as a user would. Only it knows `app-select`'s DOM.
    const flowSelect = {
        choose(name: string): void {
            element('.selected-flow-row .selector__btn')!.click();
            fixture.detectChanges();
            const option = Array.from(document.querySelectorAll<HTMLElement>('.selector__option')).find(
                (candidate) => candidate.textContent!.trim() === name
            )!;
            option.click();
            fixture.detectChanges();
        },
    };

    function open(node: SubGraphNodeModel): SubGraphNodePanelComponent {
        TestBed.configureTestingModule({
            providers: [
                { provide: FlowsApiService, useValue: { getGraphsLight: () => of(FLOWS) } },
                {
                    provide: FlowReadOnlyService,
                    useValue: { isNodeTypeReadOnly: () => false, notifyNodeTypeBlocked: () => undefined },
                },
            ],
        });
        TestBed.overrideComponent(SubGraphNodePanelComponent, {
            remove: { imports: [InputMapComponent] },
            add: { imports: [InputMapStubComponent] },
        });
        fixture = TestBed.createComponent(SubGraphNodePanelComponent);
        fixture.componentRef.setInput('node', node);
        fixture.componentRef.setInput('currentFlowId', 1);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    // jsdom has no ResizeObserver; the tooltips that show only for cut-short text need one.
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
        document.querySelectorAll('.cdk-overlay-container').forEach((overlay) => overlay.remove());
    });

    it('saves nothing for a node whose flow was deleted until a flow is chosen, then sends that flow as its subgraph', () => {
        const panel = open(BLOCKED_NODE);
        expect(panel.onSaveSilently()).toBeNull();

        flowSelect.choose('Invoices');
        const saved = panel.onSave()!;
        const previous = { nodes: [BLOCKED_NODE], connections: [] } as unknown as FlowModel;
        const current = { nodes: [saved], connections: [] } as unknown as FlowModel;
        const payload = buildBulkSavePayload(
            1,
            getNodeDiff(previous, current),
            { toCreate: [], toDelete: [], toUpdate: [] },
            current,
            new Map(),
            1
        );

        expect(saved.isBlocked).toBe(false);
        expect(saved.node_name).toBe('Billing');
        expect(saved.input_map).toEqual({ invoice: 'variables.invoice' });
        expect(saved.output_variable_path).toBe('variables.result');
        expect(payload['subgraph_node_list']).toEqual([expect.objectContaining({ id: 21, subgraph: 7 })]);
    });

    describe('Separate session', () => {
        const separateSessionCheckbox = (): HTMLInputElement =>
            element('.separate-session input[type="checkbox"]') as HTMLInputElement;
        const tick = (): void => {
            separateSessionCheckbox().click();
            fixture.detectChanges();
        };

        it.each([
            { initial: true, saved: false },
            { initial: false, saved: true },
        ])(
            'saves $saved after the checkbox is clicked on a node with separate_session $initial',
            ({ initial, saved }) => {
                const panel = open({ ...ATTACHED_NODE, separate_session: initial });

                tick();

                expect(panel.onSave()!.separate_session).toBe(saved);
            }
        );

        it('reaches the bulk save payload, and changing only it makes the node an update', () => {
            const panel = open(ATTACHED_NODE);
            tick();
            const saved = panel.onSave()!;
            const previous = { nodes: [ATTACHED_NODE], connections: [] } as unknown as FlowModel;
            const current = { nodes: [saved], connections: [] } as unknown as FlowModel;
            const nodeDiff = getNodeDiff(previous, current);

            const payload = buildBulkSavePayload(
                1,
                nodeDiff,
                { toCreate: [], toDelete: [], toUpdate: [] },
                current,
                new Map(),
                1
            );

            expect(nodeDiff.subgraphNodes.toUpdate).toHaveLength(1);
            expect(payload['subgraph_node_list']).toEqual([
                expect.objectContaining({ id: 22, separate_session: true }),
            ]);
        });
    });

    it('moves a node attached to a flow to another chosen flow', () => {
        const panel = open(ATTACHED_NODE);

        flowSelect.choose('Invoices');

        expect(panel.onSave()!.data).toEqual(FLOWS[0]);
    });
});
