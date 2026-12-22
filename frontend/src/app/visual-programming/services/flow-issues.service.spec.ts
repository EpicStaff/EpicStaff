import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { provideLoadedExecutionTimeoutLimits } from '../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { ConnectionModel } from '../core/models/connection.model';
import {
    EndNodeModel,
    FileExtractorNodeModel,
    KnowledgeRetrieverNodeModel,
    StartNodeModel,
} from '../core/models/node.model';
import { mapAgentNodeToModel } from '../utils/load/nodes/agent-node.mapper';
import { LIVE_NODE_ID, liveAgent } from '../utils/testing/live-graph.fixture';
import { FlowService } from './flow.service';
import { FlowFileAccessStore } from './flow-file-access.store';
import { FlowIssuesService } from './flow-issues.service';

const BASE = {
    backendId: 4,
    nodeUuid: null,
    position: { x: 0, y: 0 },
    ports: null,
    size: { width: 200, height: 100 },
    input_map: {},
    output_variable_path: null,
};

const extractor: FileExtractorNodeModel = {
    ...BASE,
    id: 'extractor',
    type: NodeType.FILE_EXTRACTOR,
    node_name: 'Extract',
    nodeNumber: 3,
    data: undefined,
};

const knowledge: KnowledgeRetrieverNodeModel = {
    ...BASE,
    id: 'knowledge',
    type: NodeType.KNOWLEDGE_RETRIEVER,
    node_name: 'Search',
    data: { source_collection: null, rag_type: null, rag_id: null, query: ' ' } as KnowledgeRetrieverNodeModel['data'],
};

describe('FlowIssuesService', () => {
    let service: FlowIssuesService;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [provideHttpClient(), provideHttpClientTesting(), provideLoadedExecutionTimeoutLimits()],
        });
        service = TestBed.inject(FlowIssuesService);
        TestBed.inject(FlowService).setFlow({
            nodes: [extractor, knowledge],
            connections: [],
            storageFilePermissions: [],
        });
    });

    it('lists what a run needs from a file node and a knowledge node, before any save', () => {
        expect(service.issues().map((issue) => issue.title)).toEqual([
            'Missing input file',
            'Missing collection, RAG, query',
        ]);
    });

    it('drops a server refusal about a node it checks itself', () => {
        service.runRefusal.set('File Extractor node "Extract #3" has no input file.');

        expect(service.issues().map((issue) => issue.id)).not.toContain('run-refusal');
    });

    it('keeps a refusal about a node of a subflow, without pointing at a node of this flow', () => {
        service.runRefusal.set('File Extractor node "Extract #3" has no input file in flow "Child".');

        expect(service.issues().at(-1)).toMatchObject({ id: 'run-refusal', path: undefined });
    });

    describe('Start and End nodes', () => {
        const start: StartNodeModel = {
            ...BASE,
            id: 'start',
            type: NodeType.START,
            node_name: '__start__',
            data: { initialState: {} },
        };
        const end: EndNodeModel = {
            ...BASE,
            id: 'end',
            type: NodeType.END,
            node_name: '__end_node__',
            data: { output_map: { context: 'variables.context', answer: 'state.answer' } },
        };
        const startWire = { id: 'wire', sourceNodeId: 'start', targetNodeId: 'end' } as ConnectionModel;
        let flowService: FlowService;

        beforeEach(() => {
            flowService = TestBed.inject(FlowService);
            flowService.setFlow({ nodes: [start, end], connections: [], storageFilePermissions: [] });
        });

        it('lists a Start with nothing connected and End outputs that are not flow variables', () => {
            expect(service.issues().map((issue) => issue.title)).toEqual([
                'Connect a node to Start',
                "Outputs that aren't flow variables: answer",
            ]);
        });

        it('clears the Start issue once a node is connected to it', () => {
            flowService.setFlow({ nodes: [start], connections: [startWire], storageFilePermissions: [] });

            expect(service.issues()).toEqual([]);
        });

        it('drops the server refusal for a Start of this flow, but keeps it for a subflow', () => {
            service.runRefusal.set('No node connected to start node');
            expect(service.issues().map((issue) => issue.id)).not.toContain('run-refusal');

            service.runRefusal.set('No node connected to start node in flow "Child" (used by Subflow node "Sub").');
            expect(service.issues().map((issue) => issue.id)).toContain('run-refusal');
        });
    });

    // The issues panel lists the node header's warnings: a file the agent asks for that the flow gives nothing of.
    it.each([
        { case: 'nothing given', givenActions: [], warnings: 1 },
        { case: 'all given', givenActions: ['read', 'update'], warnings: 0 },
    ])(
        'warns about a saved agent node whose surfaces ask for a file the flow does not give: $case',
        ({ givenActions, warnings }) => {
            const FLOW_ID = 42;
            const agent = mapAgentNodeToModel({ ...liveAgent, agent_definition: 3 });
            TestBed.inject(FlowService).setFlow({ nodes: [agent], connections: [], storageFilePermissions: [] });
            TestBed.inject(FlowFileAccessStore).load(FLOW_ID);
            TestBed.inject(HttpTestingController)
                .expectOne((request) => request.url.endsWith(`graphs/${FLOW_ID}/storage-access-summary/`))
                .flush({
                    storage_file_permissions: [],
                    nodes: [
                        {
                            node_type: 'agent_node',
                            id: LIVE_NODE_ID.agent,
                            node_name: 'Agent',
                            is_file_access_locked: false,
                            surface_file_requests: [
                                {
                                    storage_file: 14,
                                    reference_names: { storage_file: 'finance/' },
                                    requested_actions: ['read', 'update'],
                                    given_actions: givenActions,
                                },
                            ],
                        },
                    ],
                });

            expect(
                service.issues().filter((issue) => issue.type === 'warning' && issue.path === agent.id)
            ).toHaveLength(warnings);
        }
    );
});
