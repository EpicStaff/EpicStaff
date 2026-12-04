import { ActionCode, AuthorshipFields } from '@shared/models';

import { RagStatusConfiguration } from './base-rag.model';
import { CollectionDocument } from './document.model';
import { CollectionDetailsGraphRag } from './graph-rag.model';
import { CollectionDetailsNaiveRag } from './naive-rag.model';

export enum CreateCollectionStep {
    UPLOAD_FILES = 0,
    SELECT_RAG = 1,
    CONFIGURE = 2,
}

export interface CreateCollectionDtoRequest {
    collection_name: string;
    description?: string;
}

export enum CollectionStatus {
    EMPTY = 'empty',
    UPLOADING = 'uploading',
    COMPLETED = 'completed',
    WARNING = 'warning',
    FAILED = 'failed',
}

type FullRagConfiguration = CollectionDetailsNaiveRag | CollectionDetailsGraphRag;

export interface CreateCollectionDtoResponse extends AuthorshipFields {
    collection_id: number;
    /** The caller's actions on this item; absent on an item created locally before the next load. */
    entity_actions_allowed?: ActionCode[];
    collection_name: string;
    description: string | null;
    status: CollectionStatus;
    document_count: number;
    rag_configurations: FullRagConfiguration[];
    created_at: string;
    updated_at: string;
}

export interface GetCollectionRequest extends AuthorshipFields {
    collection_id: number;
    /** The caller's actions on this item; absent on an item built or created locally before the next load. */
    entity_actions_allowed?: ActionCode[];
    collection_name: string;
    description: string | null;
    status: CollectionStatus;
    document_count: number;
    rag_configurations: RagStatusConfiguration[];
    created_at: string;
    updated_at: string;
}

export interface DeleteCollectionResponse {
    collection_id: number;
    collection_name: string;
    deleted_content: number;
    deleted_documents: number;
    message: string;
}

export interface GetCollectionRagsResponse {
    rag_id: number;
    rag_type: string;
    rag_status: string;
    collection_id: number;
    created_at: string;
    updated_at: string;
}

export interface GetCollectionDocumentsResponse {
    collection_id: number;
    collection_name: string;
    document_count: number;
    documents: Omit<CollectionDocument, 'source_collection'>[];
}
