import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { provideLoadedExecutionTimeoutLimits } from '../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { ConnectionModel } from '../core/models/connection.model';
import {
    EndNodeModel,
    FileExtractorNodeModel,
    HumanApprovalNodeModel,
    KnowledgeRetrieverNodeModel,
    NodeModel,
    StartNodeModel,
} from '../core/models/node.model';
import { FlowService } from './flow.service';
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
        TestBed.inject(FlowService).setFlow({ nodes: [extractor, knowledge], connections: [] });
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
            flowService.setFlow({ nodes: [start, end], connections: [] });
        });

        it('lists a Start with nothing connected and End outputs that are not flow variables', () => {
            expect(service.issues().map((issue) => issue.title)).toEqual([
                'Connect a node to Start',
                "Outputs that aren't flow variables: answer",
            ]);
        });

        it('clears the Start issue once a node is connected to it', () => {
            flowService.setFlow({ nodes: [start], connections: [startWire] });

            expect(service.issues()).toEqual([]);
        });

        it('does not ask to connect Start when a trigger node can start the flow', () => {
            const trigger = { ...BASE, id: 'trigger', type: NodeType.TELEGRAM_TRIGGER, node_name: 'Bot', data: {} };
            flowService.setFlow({ nodes: [start, trigger as unknown as NodeModel], connections: [] });

            expect(service.issues().map((issue) => issue.title)).not.toContain('Connect a node to Start');
        });

        it('drops the server refusal for a Start of this flow, but keeps it for a subflow', () => {
            service.runRefusal.set('No node connected to start node');
            expect(service.issues().map((issue) => issue.id)).not.toContain('run-refusal');

            service.runRefusal.set('No node connected to start node in flow "Child" (used by Subflow node "Sub").');
            expect(service.issues().map((issue) => issue.id)).toContain('run-refusal');
        });
    });

    describe('Human Approval node', () => {
        const approvalNode = (data: Partial<HumanApprovalNodeModel['data']>): HumanApprovalNodeModel => ({
            ...BASE,
            id: 'approval',
            type: NodeType.HUMAN_APPROVAL,
            node_name: 'Refund approval',
            data: {
                message: 'Approve the refund?',
                approver_user_ids: [],
                approvers: [],
                response_type: 'boolean',
                choices: [],
                allow_multiple_choices: false,
                allow_other_answer: false,
                timeout_enabled: false,
                timeout_seconds: null,
                ...data,
            },
        });
        const approvalWarnings = () =>
            service
                .issues()
                .filter((issue) => issue.path === 'approval' && issue.type === 'warning')
                .map((issue) => issue.title);
        let flowService: FlowService;

        beforeEach(() => {
            flowService = TestBed.inject(FlowService);
        });

        it('warns in the node and in the Issues panel when no one is listed to approve', () => {
            const node = approvalNode({});
            flowService.setFlow({ nodes: [node], connections: [] });

            expect(service.nodeWarnings(node).map((badge) => badge.label)).toEqual(['No approvers']);
            expect(approvalWarnings()).toEqual(['No approvers']);
        });

        it.each([
            ['member ids', { approver_user_ids: [7] }],
            ['listed approvers only', { approvers: [{ id: null, name: 'Ana', email: 'ana@example.com' }] }],
        ])('does not warn when the node has approvers (%s) and a message', (_case, data) => {
            const node = approvalNode(data);
            flowService.setFlow({ nodes: [node], connections: [] });

            expect(service.nodeWarnings(node)).toEqual([]);
            expect(approvalWarnings()).toEqual([]);
        });
    });
});
