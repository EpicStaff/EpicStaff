import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { provideLoadedExecutionTimeoutLimits } from '../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { ConnectionModel } from '../core/models/connection.model';
import { GetHumanApprovalNodeRequest } from '../core/models/human-approval-node.model';
import {
    EndNodeModel,
    FileExtractorNodeModel,
    HumanApprovalNodeModel,
    KnowledgeRetrieverNodeModel,
    NodeModel,
    StartNodeModel,
} from '../core/models/node.model';
import { mapAgentNodeToModel } from '../utils/load/nodes/agent-node.mapper';
import { mapHumanApprovalNodeToModel } from '../utils/load/nodes/human-approval-node.mapper';
import { LIVE_NODE_ID, liveAgent, liveHumanApproval } from '../utils/testing/live-graph.fixture';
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

        it('does not ask to connect Start when a trigger node can start the flow', () => {
            const trigger = { ...BASE, id: 'trigger', type: NodeType.TELEGRAM_TRIGGER, node_name: 'Bot', data: {} };
            flowService.setFlow({
                nodes: [start, trigger as unknown as NodeModel],
                connections: [],
                storageFilePermissions: [],
            });

            expect(service.issues().map((issue) => issue.title)).not.toContain('Connect a node to Start');
        });

        it('drops the server refusal for a Start of this flow, but keeps it for a subflow', () => {
            service.runRefusal.set('No node connected to start node');
            expect(service.issues().map((issue) => issue.id)).not.toContain('run-refusal');

            service.runRefusal.set('No node connected to start node in flow "Child" (used by Subflow node "Sub").');
            expect(service.issues().map((issue) => issue.id)).toContain('run-refusal');
        });
    });

    // A file request the flow gives less of than asked runs anyway: a notice on the node, a warning in the issues panel.
    describe('Missing file access', () => {
        const FLOW_ID = 42;
        const savedAgent = () => mapAgentNodeToModel({ ...liveAgent, agent_definition: 3 });

        /** The summary of the saved flow: the agent node's surfaces ask View and Edit on `finance/`. */
        function loadSummary(givenActions: string[]): void {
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
        }

        function fileAccessReport(node: NodeModel) {
            TestBed.inject(FlowService).setFlow({ nodes: [node], connections: [], storageFilePermissions: [] });
            return {
                badges: service
                    .nodeWarnings(node)
                    .filter((badge) => badge.label === 'Missing file access')
                    .map((badge) => badge.kind),
                issues: service
                    .issues()
                    .filter((issue) => issue.title === 'Missing file access' && issue.path === node.id)
                    .map((issue) => issue.type),
            };
        }

        it.each([
            { case: 'nothing given', givenActions: [], expected: { badges: ['notice'], issues: ['warning'] } },
            {
                case: 'less given than asked',
                givenActions: ['read'],
                expected: { badges: ['notice'], issues: ['warning'] },
            },
            { case: 'all given', givenActions: ['read', 'update'], expected: { badges: [], issues: [] } },
        ])('flags a saved agent node when its surfaces get $case', ({ givenActions, expected }) => {
            loadSummary(givenActions);

            expect(fileAccessReport(savedAgent())).toEqual(expected);
        });

        it('tells on the badge where to see which files and folders the agent misses', () => {
            loadSummary([]);
            const node = savedAgent();
            TestBed.inject(FlowService).setFlow({ nodes: [node], connections: [], storageFilePermissions: [] });

            expect(
                service
                    .nodeWarnings(node)
                    .filter((badge) => badge.label === 'Missing file access')
                    .map((badge) => badge.tooltip)
            ).toEqual([
                'The agent gets less file access in this flow than its surfaces ask. Open the node to see which files and folders.',
            ]);
        });

        it('flags nothing while the summary of the flow is not loaded', () => {
            expect(fileAccessReport(savedAgent())).toEqual({ badges: [], issues: [] });
        });

        it('flags nothing on a node not saved yet', () => {
            loadSummary([]);

            expect(fileAccessReport({ ...savedAgent(), backendId: null })).toEqual({ badges: [], issues: [] });
        });
    });

    describe('Human Approval node', () => {
        const NONE_LISTED = { approver_user_ids: [], approvers: [] };
        /** Every listed member left or was deactivated; a reader who may not view members gets the same `approvers: []`. */
        const NONE_ACTIVE = { approver_user_ids: [7], approvers: [], has_active_approvers: false };
        const HIDDEN_ACTIVE = { approver_user_ids: [7], approvers: [], has_active_approvers: true };

        /** The node as the editor loads it from the graph GET. */
        const approvalNode = (fields: Partial<GetHumanApprovalNodeRequest>): HumanApprovalNodeModel => ({
            ...mapHumanApprovalNodeToModel({ ...liveHumanApproval, ...fields }),
            id: 'approval',
        });
        const showNode = (node: HumanApprovalNodeModel) =>
            TestBed.inject(FlowService).setFlow({ nodes: [node], connections: [], storageFilePermissions: [] });
        const badgeLabels = (node: HumanApprovalNodeModel) => service.nodeWarnings(node).map((badge) => badge.label);
        const listedIssues = () => service.issues().map((issue) => [issue.type, issue.title]);

        it('lists missing approvers as an error, since they block a run, and a missing message as a warning', () => {
            const node = approvalNode({ ...NONE_LISTED, message: '' });
            showNode(node);

            expect(badgeLabels(node)).toEqual(['No approvers', 'No message']);
            expect(listedIssues()).toEqual([
                ['error', 'No approvers'],
                ['warning', 'No message'],
            ]);
        });

        it('shows "No approvers" when members are listed but none of them is active', () => {
            const node = approvalNode(NONE_ACTIVE);
            showNode(node);

            expect(badgeLabels(node)).toEqual(['No approvers']);
            expect(listedIssues()).toEqual([['error', 'No approvers']]);
        });

        it.each([
            ['member ids', { approver_user_ids: [7], approvers: [] }],
            [
                'listed approvers only',
                { approver_user_ids: [], approvers: [{ id: null, name: 'Ana', email: 'ana@example.com' }] },
            ],
            ['member ids the server says are active', HIDDEN_ACTIVE],
        ])('shows no issue when the node has approvers (%s) and a message', (_case, fields) => {
            const node = approvalNode(fields);
            showNode(node);

            expect(badgeLabels(node)).toEqual([]);
            expect(listedIssues()).toEqual([]);
        });

        it.each([
            ['no one is listed', NONE_LISTED],
            ['no listed member is active', NONE_ACTIVE],
        ])('does not repeat the server refusal next to "No approvers" when %s', (_case, fields) => {
            showNode(approvalNode(fields));
            service.runRefusal.set('Human approval node "Refund approval #14" has no active approvers.');

            expect(service.issues().map((issue) => issue.title)).toEqual(['No approvers']);
        });

        it('shows the server refusal on the node when its approvers left after the flow was loaded', () => {
            showNode(approvalNode(HIDDEN_ACTIVE));
            service.runRefusal.set('Human approval node "Refund approval #14" has no active approvers.');

            expect(service.issues()).toEqual([
                expect.objectContaining({ id: 'run-refusal', type: 'error', path: 'approval' }),
            ]);
        });

        // The refusal is read again only after a save, so until then it is about the approvers before the change.
        it('lists neither "No approvers" nor the old server refusal once the approvers are changed, before a save', () => {
            const loaded = approvalNode(NONE_ACTIVE);
            showNode(loaded);
            service.runRefusal.set('Human approval node "Refund approval #14" has no active approvers.');

            const changed = { approver_user_ids: [8], has_active_approvers: undefined };
            TestBed.inject(FlowService).updateNode({ ...loaded, data: { ...loaded.data, ...changed } });

            expect(service.issues()).toEqual([]);
        });

        it.each([
            ['are active', HIDDEN_ACTIVE],
            ['are not active', NONE_ACTIVE],
            ['changed since the last save', { approver_user_ids: [8], approvers: [] }],
        ])('shows a refusal of the node for another reason when its approvers %s', (_case, fields) => {
            showNode(approvalNode(fields));
            service.runRefusal.set('Human approval node "Refund approval #14" has no message.');

            expect(service.issues().at(-1)).toMatchObject({ id: 'run-refusal', path: 'approval' });
        });

        it('keeps a refusal about a subflow node, without pointing at the node of this flow with the same label', () => {
            showNode(approvalNode(NONE_LISTED));
            service.runRefusal.set(
                'Human approval node "Refund approval #14" has no active approvers in flow "Child".'
            );

            expect(service.issues().at(-1)).toMatchObject({ id: 'run-refusal', path: undefined });
        });
    });
});
