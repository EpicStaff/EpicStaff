import { signal } from '@angular/core';
import { BulkDeleteOptions, BulkDeleteResponse, BulkDeleteTarget } from '@shared/models';
import { StorageService } from '@shared/services';
import { catchError, finalize, Observable, of, tap, throwError } from 'rxjs';
import { shareReplay } from 'rxjs/operators';

export interface RealtimeConfigApi<T, C, U> {
    getAll(): Observable<T[]>;
    getById(id: number): Observable<T>;
    create(data: C): Observable<T>;
    update(data: U): Observable<T>;
    bulkDelete(ids: number[], options?: BulkDeleteOptions): Observable<BulkDeleteResponse>;
}

export abstract class BaseRealtimeConfigStorageService<T extends { id: number }, C, U extends { id: number }>
    implements StorageService, BulkDeleteTarget
{
    protected abstract readonly api: RealtimeConfigApi<T, C, U>;

    private configsRequest$?: Observable<T[]>;
    /** Bumped by clear(): a list request sent under an older generation never writes the cache. */
    private cacheGeneration = 0;
    private readonly configsSignal = signal<T[]>([]);
    private readonly configsLoaded = signal<boolean>(false);

    public readonly configs = this.configsSignal.asReadonly();
    public readonly isConfigsLoaded = this.configsLoaded.asReadonly();

    getAllConfigs(forceRefresh = false): Observable<T[]> {
        if (this.configsLoaded() && !forceRefresh) return of(this.configsSignal());
        if (this.configsRequest$ && !forceRefresh) return this.configsRequest$;

        // shareReplay without refCount keeps the request alive when its subscribers leave. A request that outlives a
        // clear() still answers its subscribers, but its configs belong to the organization before and skip the cache.
        const generation = this.cacheGeneration;
        const request$: Observable<T[]> = this.api.getAll().pipe(
            tap((configs) => {
                if (generation !== this.cacheGeneration) return;
                this.configsSignal.set(configs);
                this.configsLoaded.set(true);
            }),
            finalize(() => {
                // A newer request (a forced refresh, or one sent after a clear) stays shared.
                if (generation === this.cacheGeneration && this.configsRequest$ === request$) {
                    this.configsRequest$ = undefined;
                }
            }),
            shareReplay(1)
        );
        this.configsRequest$ = request$;
        return request$;
    }

    /**
     * One config: from the cache when it holds it, else fetched by id without loading the whole list. A fetched
     * config joins `configs`, so readers of the cache see it too.
     */
    getConfig(id: number): Observable<T> {
        const cached = this.configsSignal().find((config) => config.id === id);
        return cached ? of(cached) : this.api.getById(id).pipe(tap((config) => this.upsertConfig(config)));
    }

    createConfig(data: C): Observable<T> {
        return this.api.create(data).pipe(
            tap((config) => this.configsSignal.update((configs) => [config, ...configs])),
            catchError((err) => throwError(() => err))
        );
    }

    updateConfig(data: U): Observable<T> {
        return this.api.update(data).pipe(
            tap((updated) => this.upsertConfig(updated)),
            catchError((err) => throwError(() => err))
        );
    }

    previewBulkDelete(ids: number[]): Observable<BulkDeleteResponse> {
        return this.api.bulkDelete(ids, { dryRun: true });
    }

    bulkDelete(ids: number[]): Observable<BulkDeleteResponse> {
        return this.api
            .bulkDelete(ids)
            .pipe(tap((response) => this.removeFromCache([...response.deleted_ids, ...response.not_found_ids])));
    }

    removeFromCache(ids: number[]): void {
        if (ids.length === 0) return;
        const idSet = new Set(ids);
        this.configsSignal.update((configs) => configs.filter((c) => !idSet.has(c.id)));
    }

    markConfigsOutdated(): void {
        this.configsLoaded.set(false);
    }

    /**
     * Forgets the configs: they belong to one organization, so an organization switch or a sign-out drops them. A list
     * request still in flight still answers its subscribers, but it was sent for the organization before, so it
     * must not refill the cache.
     */
    clear(): void {
        this.cacheGeneration++;
        this.configsSignal.set([]);
        this.configsLoaded.set(false);
        this.configsRequest$ = undefined;
    }

    /** Replaces the cached config with the same id, or adds it in front when the cache does not hold it. */
    private upsertConfig(config: T): void {
        this.configsSignal.update((configs) => {
            const index = configs.findIndex((candidate) => candidate.id === config.id);
            if (index < 0) return [config, ...configs];
            const copy = [...configs];
            copy[index] = config;
            return copy;
        });
    }
}
