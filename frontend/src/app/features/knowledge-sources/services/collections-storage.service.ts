import { inject, Injectable, signal } from '@angular/core';
import { StorageService } from '@shared/services';
import { catchError, delay, Observable, of, Subject, tap, throwError } from 'rxjs';
import { shareReplay } from 'rxjs/operators';

import { RagStatus, RagType } from '../models/base-rag.model';
import {
    CreateCollectionDtoResponse,
    DeleteCollectionResponse,
    GetCollectionRequest,
} from '../models/collection.model';
import { CollectionDetailsGraphRag } from '../models/graph-rag.model';
import { CollectionDetailsNaiveRag } from '../models/naive-rag.model';
import { CollectionsApiService } from './collections-api.service';

/** The custom names of a RAG's embedding and LLM configs; null when unknown or not used by the RAG. */
export interface RagModelNames {
    embedderName: string | null;
    llmName: string | null;
}

@Injectable({
    providedIn: 'root',
})
export class CollectionsStorageService implements StorageService {
    // List of collection preview
    private collectionsSignal = signal<GetCollectionRequest[]>([]);
    private collectionsLoaded = signal<boolean>(false);
    public readonly collections = this.collectionsSignal.asReadonly();
    public readonly isCollectionsLoaded = this.collectionsLoaded.asReadonly();

    // List of collection details
    private fullCollectionsSignal = signal<CreateCollectionDtoResponse[]>([]);
    private fullCollectionsLoaded = signal<boolean>(false);
    public readonly fullCollections = this.fullCollectionsSignal.asReadonly();
    // public readonly isFullCollectionsLoaded = this.fullCollectionsLoaded.asReadonly();

    // Config ids currently indexing/queued: rebuilt from polled collection data,
    // set immediately on run indexing for instant spinners.
    private processingConfigIdsSignal = signal<Set<number>>(new Set());
    public readonly processingConfigIds = this.processingConfigIdsSignal.asReadonly();

    private selectedCollectionIdSignal = signal<number | null>(null);
    public readonly selectedCollectionId = this.selectedCollectionIdSignal.asReadonly();

    setSelectedCollectionId(id: number | null): void {
        this.selectedCollectionIdSignal.set(id);
    }

    /**
     * The loaded collection with this id, its details first, else its list row; undefined when neither is loaded.
     * Its `entity_actions_allowed` say what the user may do with it (`canOnEntity`).
     */
    findCollection(
        collectionId: number | null | undefined
    ): CreateCollectionDtoResponse | GetCollectionRequest | undefined {
        if (collectionId == null) return undefined;
        return (
            this.fullCollectionsSignal().find((collection) => collection.collection_id === collectionId) ??
            this.collectionsSignal().find((collection) => collection.collection_id === collectionId)
        );
    }

    readonly collectionDeleted$ = new Subject<number>();

    markConfigsAsProcessing(configIds: number[]): void {
        this.processingConfigIdsSignal.update((ids) => new Set([...ids, ...configIds]));
    }

    // Looks up a rag's status from the polled collection details, regardless of which
    // collection it belongs to. Returns null when the rag hasn't been seen by a poll
    // yet (e.g. right after creation, before markRagAsProcessing/the next tick land).
    // `ragType` is required: naive_rag_id and graph_rag_id are independent auto-increment
    // primary keys on separate backend tables, so the same numeric id can refer to a
    // naive rag in one collection and a graph rag in another — matching on id alone
    // could silently return the wrong rag's status.
    getRagStatus(ragId: number, ragType: RagType): RagStatus | null {
        for (const c of this.fullCollectionsSignal()) {
            const found = c.rag_configurations.find((r) => r.rag_id === ragId && r.rag_type === ragType);
            if (found) return found.status;
        }
        return null;
    }

    /**
     * Whether a cached graph RAG has index data, built here or imported. Matched on id and type (naive and graph
     * ids can collide, see `getRagStatus`); false when the RAG isn't cached.
     */
    isGraphRagIndexed(ragId: number): boolean {
        for (const collection of this.fullCollectionsSignal()) {
            const rag = collection.rag_configurations.find(
                (configuration) => configuration.rag_id === ragId && configuration.rag_type === 'graph'
            );
            if (rag) return 'processed_at' in rag && rag.processed_at != null;
        }
        return false;
    }

    /**
     * The embedder and LLM names of a cached RAG, matched on id and type (naive and graph ids can collide, see
     * `getRagStatus`). Both null when the collection or the RAG isn't cached.
     */
    getRagModelNames(collectionId: number, ragId: number, ragType: RagType): RagModelNames {
        const collection = this.fullCollectionsSignal().find((candidate) => candidate.collection_id === collectionId);
        const rag = collection?.rag_configurations.find(
            (configuration) => configuration.rag_id === ragId && configuration.rag_type === ragType
        );
        return {
            embedderName: rag?.embedder_name || null,
            llmName: (rag && 'llm_name' in rag && rag.llm_name) || null,
        };
    }

    // Optimistically sets the given rag's status to 'processing' in the fullCollections cache.
    // Polling will overwrite on next tick.
    markRagAsProcessing(ragId: number): void {
        this.fullCollectionsSignal.update((collections) =>
            collections.map((c) => ({
                ...c,
                rag_configurations: c.rag_configurations.map((r) =>
                    r.rag_id === ragId ? { ...r, status: 'processing' } : r
                ),
            }))
        );
    }

    private rebuildProcessingConfigIds(): void {
        this.processingConfigIdsSignal.set(
            new Set(
                this.fullCollectionsSignal().flatMap((c) =>
                    c.rag_configurations.flatMap((r) => {
                        if (r.rag_type === 'naive') {
                            return (r as CollectionDetailsNaiveRag).indexing_document_config_ids;
                        }
                        if (r.rag_type === 'graph') {
                            return (r as CollectionDetailsGraphRag).processing_document_ids ?? [];
                        }
                        return [];
                    })
                )
            )
        );
    }

    private readonly collectionsApiService = inject(CollectionsApiService);

    createCollection(): Observable<CreateCollectionDtoResponse> {
        return this.collectionsApiService.createCollection().pipe(
            tap((newCollection: CreateCollectionDtoResponse) => {
                this.updateOrCreateCollectionInCache(newCollection);
            }),
            catchError((err) => throwError(() => err))
        );
    }

    getCollections(forceRefresh = false): Observable<GetCollectionRequest[]> {
        if (this.collectionsLoaded() && !forceRefresh) {
            return of(this.collectionsSignal());
        }
        return this.collectionsApiService.getCollections().pipe(
            tap((collections) => {
                this.setCollections(collections);
            }),
            delay(this.collectionsLoaded() ? 0 : 300),
            shareReplay(1),
            catchError((err) => {
                this.collectionsLoaded.set(false);
                return throwError(() => err);
            })
        );
    }

    setCollections(collections: GetCollectionRequest[]) {
        this.collectionsSignal.set(this.sortByCreatedAtDesc(collections));
        this.collectionsLoaded.set(true);
    }

    // Backend has no guaranteed ORDER BY on the collections list endpoint,
    // so newest-first is enforced here rather than relying on array/insertion order.
    private sortByCreatedAtDesc<T extends { created_at: string }>(items: T[]): T[] {
        return [...items].sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
    }

    getFullCollection(id: number, forceRefresh = false): Observable<CreateCollectionDtoResponse | null> {
        const cachedCollection = this.fullCollectionsSignal().find((c) => c.collection_id === id);
        if (cachedCollection && !forceRefresh) {
            return of(cachedCollection);
        }

        return this.collectionsApiService.getCollectionById(id).pipe(
            tap((collection: CreateCollectionDtoResponse) => {
                this.updateOrCreateCollectionInCache(collection);
            }),
            delay(this.fullCollectionsLoaded() ? 0 : 300),
            catchError((err) => throwError(() => err))
        );
    }

    updateCollectionById(
        id: number,
        body: Partial<CreateCollectionDtoResponse>
    ): Observable<CreateCollectionDtoResponse> {
        return this.collectionsApiService.updateCollectionById(id, body).pipe(
            tap((updated) => {
                this.mergeUpdateIntoCache(updated, body);
            }),
            catchError((err) => throwError(() => err))
        );
    }

    deleteCollectionById(id: number): Observable<DeleteCollectionResponse> {
        return this.collectionsApiService.deleteCollectionById(id).pipe(
            tap(() => {
                // this.toastService.success('Collection deleted');
                this.deleteCollectionFromCache(id);
            }),
            catchError((err) => throwError(() => err))
        );
    }

    updateDocumentCount(collectionId: number, newCount: number): void {
        this.collectionsSignal.update((collections) => {
            const index = collections.findIndex((c) => c.collection_id === collectionId);
            if (index < 0) return collections;
            const updated = [...collections];
            updated[index] = { ...updated[index], document_count: newCount };
            return updated;
        });

        this.fullCollectionsSignal.update((collections) => {
            const index = collections.findIndex((c) => c.collection_id === collectionId);
            if (index < 0) return collections;
            const updated = [...collections];
            updated[index] = { ...updated[index], document_count: newCount };
            return updated;
        });
    }

    updateOrCreateCollectionInCache(updated: CreateCollectionDtoResponse): void {
        const { rag_configurations, ...rest } = updated;

        this.collectionsSignal.update((collections) => {
            const index = collections.findIndex((c) => c.collection_id === rest.collection_id);
            if (index >= 0) {
                const updatedCollections = [...collections];
                updatedCollections[index] = {
                    ...collections[index],
                    ...rest,
                    rag_configurations: rag_configurations ?? collections[index].rag_configurations,
                };
                return updatedCollections;
            }
            return this.sortByCreatedAtDesc([
                ...collections,
                { ...rest, rag_configurations: rag_configurations ?? [] },
            ]);
        });

        this.fullCollectionsSignal.update((collections) => {
            const index = collections.findIndex((c) => c.collection_id === updated.collection_id);
            if (index >= 0) {
                collections[index] = updated;
            } else {
                collections.push(updated);
            }
            return [...collections];
        });

        this.rebuildProcessingConfigIds();
    }

    clear(): void {
        this.collectionsSignal.set([]);
        this.collectionsLoaded.set(false);
        this.fullCollectionsSignal.set([]);
        this.fullCollectionsLoaded.set(false);
        this.processingConfigIdsSignal.set(new Set());
        this.selectedCollectionIdSignal.set(null);
    }

    /**
     * Applies a PATCH response, taking from it only the fields that were sent plus the edit metadata. The
     * collection page saves one field at a time in order, but the create-collection wizard saves the name and
     * the guidance of the same collection on their own, outside that queue; taking the whole response would let
     * one save's older copy of the other field overwrite a newer value in the cache.
     */
    private mergeUpdateIntoCache(
        updated: CreateCollectionDtoResponse,
        body: Partial<CreateCollectionDtoResponse>
    ): void {
        const cached = this.fullCollectionsSignal().find((c) => c.collection_id === updated.collection_id);
        if (!cached) {
            this.updateOrCreateCollectionInCache(updated);
            return;
        }
        const sentFields = Object.fromEntries(
            Object.keys(body).map((key) => [key, updated[key as keyof CreateCollectionDtoResponse]])
        ) as Partial<CreateCollectionDtoResponse>;
        this.updateOrCreateCollectionInCache({
            ...cached,
            ...sentFields,
            updated_at: updated.updated_at,
            last_edited_by: updated.last_edited_by,
            last_edited_at: updated.last_edited_at,
        });
    }

    private deleteCollectionFromCache(id: number) {
        this.collectionDeleted$.next(id);

        const currentCollections = this.collectionsSignal();
        const updatedCollections = currentCollections.filter((p) => p.collection_id !== id);
        this.collectionsSignal.set(updatedCollections);

        const currentFullCollections = this.fullCollectionsSignal();
        const updatedFullCollections = currentFullCollections.filter((p) => p.collection_id !== id);
        this.fullCollectionsSignal.set(updatedFullCollections);
    }
}
