import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';

import { provideLoadedExecutionTimeoutLimits } from '../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { FileExtractorNodeModel, KnowledgeRetrieverNodeModel } from '../core/models/node.model';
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
});
