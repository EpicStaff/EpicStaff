import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NodeType, WebhookTriggerModel } from '@shared/models';
import { LlmConfigStorageService, WebhookTriggerService } from '@shared/services';
import { of } from 'rxjs';

import { AgentDefinitionsApiService } from '../../../features/agent-definitions/services/agent-definitions-api.service';
import { KeyValueTablesStorageService } from '../../../features/key-value-tables/services/key-value-tables-storage.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { NodeModel, SubGraphNodeModel } from '../../core/models/node.model';
import { FlowService } from '../../services/flow.service';
import { FlowReadOnlyService } from '../../services/flow-readonly.service';
import { SavedFlowStateService } from '../../services/saved-flow-state.service';
import { WebhookTriggerStatesStorageService } from '../../services/webhook-trigger-states-storage.service';
import { mapGraphDtoToFlowModel } from '../../utils/load/map-graph-dto-to-flow-model';
import { mapSubGraphNodeToModel } from '../../utils/load/nodes/subgraph-node.mapper';
import { LIVE_WEBHOOK_TRIGGER_ID, liveGraph } from '../../utils/testing/live-graph.fixture';
import { FlowBaseNodeComponent } from './flow-base-node.component';

/** The node reads webhook trigger states through services that need HttpClient; only trigger nodes send a request. */
const HTTP_PROVIDERS = [provideHttpClient(), provideHttpClientTesting()];

describe('FlowBaseNodeComponent subflow node whose flow was deleted', () => {
    // The backend nulls `subgraph` once the target flow is deleted; the loader then flags the node.
    const BLOCKED_SUBFLOW_NODE: SubGraphNodeModel = {
        ...mapSubGraphNodeToModel({
            id: 21,
            uuid: '00000000-0000-4000-8000-000000000021',
            created_at: '2026-01-01T00:00:00Z',
            node_number: 2,
            node_name: 'Billing',
            graph: 1,
            subgraph: null,
            subgraph_detail: null,
            input_map: {},
            output_variable_path: null,
            metadata: {},
            created_by: null,
            last_edited_by: null,
            last_edited_at: null,
        }),
        isBlocked: true,
    };
    const REATTACHED_SUBFLOW_NODE: SubGraphNodeModel = {
        ...BLOCKED_SUBFLOW_NODE,
        data: { id: 7, uuid: 'invoices-uuid', name: 'Invoices', description: '', tags: [] },
        isBlocked: false,
    };

    beforeEach(() =>
        TestBed.configureTestingModule({
            providers: [
                ...HTTP_PROVIDERS,
                { provide: FlowReadOnlyService, useValue: { isReadOnly: signal(false) } },
                { provide: AgentDefinitionsApiService, useValue: { definitions: signal([]) } },
                { provide: LlmConfigStorageService, useValue: { isConfigsLoaded: signal(false), configs: signal([]) } },
                { provide: KeyValueTablesStorageService, useValue: { tables: signal([]), loadTables: () => of([]) } },
            ],
        })
    );

    /** Clicks Unpack on the node and returns how many unpacks it asked for. */
    function clickUnpack(node: NodeModel): number {
        const fixture = TestBed.createComponent(FlowBaseNodeComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        let unpacked = 0;
        fixture.componentInstance.unpackClicked.subscribe(() => unpacked++);
        fixture.nativeElement.querySelector('.unpack-button').click();
        return unpacked;
    }

    it('lets Unpack run only while the node points to an existing flow', () => {
        expect(clickUnpack(BLOCKED_SUBFLOW_NODE)).toBe(0);
        expect(clickUnpack(REATTACHED_SUBFLOW_NODE)).toBe(1);
    });
});

describe('FlowBaseNodeComponent "on" dot of a trigger node', () => {
    const TRIGGERS_URL = '/api/webhook-triggers/';
    const loadedNodes = mapGraphDtoToFlowModel(liveGraph).nodes;

    let http: HttpTestingController;

    /** A node as a loaded flow has it. Ports are drawn through foblex directives that need a flow canvas; the dot does not depend on them. */
    function loadedNode(type: NodeType, data: Record<string, unknown> = {}): NodeModel {
        const node = loadedNodes.find((candidate) => candidate.type === type)!;
        return { ...node, ports: [], data: { ...(node.data as object), ...data } } as NodeModel;
    }
    const webhookNode = (webhookTrigger: number | null): NodeModel =>
        loadedNode(NodeType.WEBHOOK_TRIGGER, { webhook_trigger: webhookTrigger });

    const trigger = (id: number, isEnabled: boolean): WebhookTriggerModel => ({
        id,
        path: `hook-${id}`,
        is_enabled: isEnabled,
    });

    function setUp({ canReadWebhooks = true } = {}): void {
        TestBed.configureTestingModule({
            providers: [
                ...HTTP_PROVIDERS,
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: PermissionsService, useValue: { can: () => canReadWebhooks } },
                { provide: FlowReadOnlyService, useValue: { isReadOnly: signal(false) } },
                { provide: AgentDefinitionsApiService, useValue: { definitions: signal([]) } },
                { provide: LlmConfigStorageService, useValue: { isConfigsLoaded: signal(false), configs: signal([]) } },
                { provide: KeyValueTablesStorageService, useValue: { tables: signal([]), loadTables: () => of([]) } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        // A node is drawn inside a flow canvas, which this stands for.
        TestBed.inject(WebhookTriggerStatesStorageService).attachCanvas();
    }

    function render(node: NodeModel): ComponentFixture<FlowBaseNodeComponent> {
        const fixture = TestBed.createComponent(FlowBaseNodeComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        return fixture;
    }

    function answerTriggerList(triggers: WebhookTriggerModel[]): void {
        http.expectOne({ method: 'GET', url: TRIGGERS_URL }).flush({ results: triggers });
    }

    /** What the Online switch of a node panel does: the trigger is switched on the backend, then listed again. */
    function switchTrigger(id: number, isEnabled: boolean): void {
        TestBed.inject(WebhookTriggerService).setEnabled(id, isEnabled).subscribe();
        http.expectOne({ method: 'PATCH', url: `${TRIGGERS_URL}${id}/` }).flush(trigger(id, isEnabled));
        answerTriggerList([trigger(id, isEnabled)]);
    }

    const hasDot = (fixture: ComponentFixture<FlowBaseNodeComponent>): boolean => {
        fixture.detectChanges();
        return fixture.nativeElement.querySelector('.title .active-dot') !== null;
    };

    afterEach(() => http.verify());

    it('follows a switch from the node panel, both ways, without making the flow unsaved', () => {
        setUp();
        const node = webhookNode(LIVE_WEBHOOK_TRIGGER_ID);
        TestBed.inject(FlowService).setFlow({ nodes: [node], connections: [] });
        TestBed.inject(SavedFlowStateService).setSavedFlow({ nodes: [node], connections: [] });
        const unsaved = TestBed.inject(SavedFlowStateService).hasUnsavedChanges;
        const fixture = render(node);
        answerTriggerList([trigger(LIVE_WEBHOOK_TRIGGER_ID, true)]);
        expect(hasDot(fixture)).toBe(true);

        switchTrigger(LIVE_WEBHOOK_TRIGGER_ID, false);
        expect(hasDot(fixture)).toBe(false);
        expect(unsaved()).toBe(false);

        switchTrigger(LIVE_WEBHOOK_TRIGGER_ID, true);
        expect(hasDot(fixture)).toBe(true);
        expect(unsaved()).toBe(false);
    });

    it('asks for no trigger list and shows no dot to a user who may not read webhook triggers', () => {
        setUp({ canReadWebhooks: false });

        // http.verify() fails on any request.
        expect(hasDot(render(webhookNode(LIVE_WEBHOOK_TRIGGER_ID)))).toBe(false);
    });
});
