import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';
import { of, throwError } from 'rxjs';

import {
    GetCollectionRagsResponse,
    GetCollectionRequest,
} from '../../../../features/knowledge-sources/models/collection.model';
import { CollectionsApiService } from '../../../../features/knowledge-sources/services/collections-api.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { KnowledgeRetrieverNodeModel } from '../../../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { liveNodeOfType, openPanelOnChangesTab } from '../node-panel-diff.testing';
import { KnowledgeRetrieverNodePanelComponent } from './knowledge-retriever-node-panel.component';

const VISIBLE_COLLECTION = { collection_id: 3, collection_name: 'Handbook' } as GetCollectionRequest;
const HIDDEN_COLLECTION_ID = 9;

// The backend keeps the id of a collection the user can't view and names it in `reference_names`.
const HIDDEN_COLLECTION_NODE = {
    id: 'knowledge-1',
    backendId: 14,
    nodeUuid: 'node-uuid-knowledge-1',
    type: NodeType.KNOWLEDGE_RETRIEVER,
    node_name: 'Knowledge #1',
    data: {
        source_collection: HIDDEN_COLLECTION_ID,
        rag_type: 'naive',
        rag_id: 4,
        search_method: null,
        search_configs: { naive: { search_limit: 3 } },
        query: '{question}',
    },
    referenceNames: { source_collection: 'Salaries' },
    position: { x: 0, y: 0 },
    ports: null,
    size: { width: 200, height: 100 },
    input_map: { question: 'variables.question' },
    output_variable_path: null,
} as unknown as KnowledgeRetrieverNodeModel;

describe('KnowledgeRetrieverNodePanelComponent with a collection the user cannot see', () => {
    function open(): KnowledgeRetrieverNodePanelComponent {
        TestBed.configureTestingModule({
            providers: [
                // A user who may edit the flow.
                { provide: PermissionsService, useValue: { can: () => true } },
                {
                    provide: CollectionsApiService,
                    useValue: {
                        getCollections: () => of([VISIBLE_COLLECTION]),
                        // The RAGs of a collection the user can't view are refused like a missing collection.
                        getRagsByCollectionId: (id: number) =>
                            id === HIDDEN_COLLECTION_ID
                                ? throwError(() => new HttpErrorResponse({ status: 404 }))
                                : of<GetCollectionRagsResponse[]>([
                                      { rag_id: 11, rag_type: 'naive' } as GetCollectionRagsResponse,
                                  ]),
                    },
                },
            ],
        });
        TestBed.overrideComponent(KnowledgeRetrieverNodePanelComponent, { set: { template: '', imports: [] } });
        const fixture = TestBed.createComponent(KnowledgeRetrieverNodePanelComponent);
        fixture.componentRef.setInput('node', HIDDEN_COLLECTION_NODE);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    it('lists the saved collection by name, locked, so it cannot be picked again', () => {
        expect(open().collectionItems()).toEqual([
            { name: 'No collection', value: null },
            { name: 'Handbook', value: 3 },
            {
                name: 'Salaries',
                value: HIDDEN_COLLECTION_ID,
                icon: 'lock',
                disabled: true,
                tip: "You don't have access to this knowledge collection",
            },
        ]);
    });

    it('saves the collection and its RAG unchanged', () => {
        const saved = open().onSave()!;

        expect(saved.data).toEqual(
            expect.objectContaining({
                source_collection: HIDDEN_COLLECTION_ID,
                rag_type: 'naive',
                rag_id: 4,
                search_configs: { naive: { search_limit: 3 } },
            })
        );
    });

    it('replaces it with a picked collection', () => {
        const panel = open();

        panel.form.get('knowledge_collection')!.setValue(3);

        expect(panel.onSave()!.data.source_collection).toBe(3);
    });
});

describe('KnowledgeRetrieverNodePanelComponent', () => {
    it('saves "Continue if search fails" with the node once turned on', () => {
        const node = liveNodeOfType(NodeType.KNOWLEDGE_RETRIEVER) as KnowledgeRetrieverNodeModel;
        const fixture = openPanelOnChangesTab(
            KnowledgeRetrieverNodePanelComponent,
            { ...node, data: { ...node.data, continue_on_search_error: false } },
            [],
            { onChangesTab: false },
            [{ provide: FLOW_EDITOR_PREVIEW, useValue: false }]
        );
        const toggle = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            'input[aria-label="Continue if search fails"]'
        )!;

        toggle.click();
        fixture.detectChanges();

        expect(fixture.componentInstance.onSaveSilently()?.data.continue_on_search_error).toBe(true);
    });
});
