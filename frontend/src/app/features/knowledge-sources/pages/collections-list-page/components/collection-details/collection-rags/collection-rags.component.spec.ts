import { Dialog } from '@angular/cdk/dialog';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../../../services/notifications';
import { CollectionStatus, CreateCollectionDtoResponse } from '../../../../../models/collection.model';
import { CollectionDetailsNaiveRag } from '../../../../../models/naive-rag.model';
import { CollectionsStorageService } from '../../../../../services/collections-storage.service';
import { GraphRagDocumentsStorageService } from '../../../../../services/graph-rag-documents-storage.service';
import { NaiveRagDocumentsStorageService } from '../../../../../services/naive-rag-documents-storage.service';
import { RagDeleteRegistryService } from '../../../../../services/rag-delete-registry.service';
import { CollectionRagsComponent } from './collection-rags.component';

const NAIVE_RAG: CollectionDetailsNaiveRag = {
    chunks_count: 0,
    document_configs_count: 0,
    embedder_id: 1,
    embedder_name: 'embedder',
    embeddings_count: 0,
    indexing_document_config_ids: [],
    is_ready_for_indexing: true,
    message: null,
    rag_id: 1,
    rag_type: 'naive',
    status: 'completed',
    indexing_usage: {},
    created_at: '2026-03-12T13:28:23Z',
    updated_at: '2026-03-12T13:28:23Z',
};

const COLLECTION: CreateCollectionDtoResponse = {
    collection_id: 1,
    collection_name: 'Docs',
    description: '',
    status: CollectionStatus.COMPLETED,
    document_count: 0,
    rag_configurations: [NAIVE_RAG],
    created_at: '2026-03-12T13:28:23Z',
    updated_at: '2026-03-12T13:28:23Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

describe('CollectionRagsComponent Delete', () => {
    // Deleting a RAG edits its collection (backend: Edit on it); the role's Delete decides nothing.
    it.each<[string, ActionCode[], boolean]>([
        ['with Edit on the collection', [ActionCode.Read, ActionCode.Update], true],
        ['with only View and Delete on the collection', [ActionCode.Read, ActionCode.Delete], false],
    ])('offers deleting a RAG only %s', (_case, entityActions, offered) => {
        TestBed.configureTestingModule({
            providers: [
                // The role allows nothing: only the user's own actions on the collection decide.
                { provide: PermissionsService, useValue: { can: () => false } },
                { provide: Dialog, useValue: { open: vi.fn(() => ({ closed: of(undefined) })) } },
                { provide: ToastService, useValue: {} },
                { provide: CollectionsStorageService, useValue: { getFullCollection: () => of(null) } },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: RagDeleteRegistryService, useValue: {} },
                { provide: NaiveRagDocumentsStorageService, useValue: {} },
                { provide: GraphRagDocumentsStorageService, useValue: {} },
            ],
        });
        const fixture = TestBed.createComponent(CollectionRagsComponent);
        fixture.componentRef.setInput('collection', { ...COLLECTION, entity_actions_allowed: entityActions });
        fixture.detectChanges();

        const host = fixture.nativeElement as HTMLElement;
        expect(host.querySelector('[aria-label="Delete Naive RAG"]') !== null).toBe(offered);
    });
});
