import { inject, Injectable, signal } from '@angular/core';
import { GetDefaultModelsResponse, UpdateDefaultModelsRequest } from '@shared/models';
import { defer, finalize, Observable, of, shareReplay, tap } from 'rxjs';

import { StorageService } from '../app-storage.service';
import { DefaultModelsService } from './default-models.service';

@Injectable({ providedIn: 'root' })
export class DefaultModelsStorageService implements StorageService {
    private readonly defaultModelsApiService = inject(DefaultModelsService);

    private defaultModelsSignal = signal<GetDefaultModelsResponse | null>(null);
    private modelsLoaded = signal<boolean>(false);

    /** The request still in flight; callers that need no fresh data share it instead of sending another one. */
    private pendingLoad: Observable<GetDefaultModelsResponse> | null = null;
    /** Bumped whenever the data of an in-flight request stops being the newest, so its response is not stored. */
    private loadGeneration = 0;

    public readonly defaultModels = this.defaultModelsSignal.asReadonly();
    public readonly isDefaultModelsLoaded = this.modelsLoaded.asReadonly();

    /**
     * Returns the cached defaults, or joins the request already in flight, or sends a new one.
     * `forceRefresh` always sends a new request: one already in flight may have been answered before the change the
     * caller wants to see. Its callers still get its response, but only the newest request writes to the cache.
     */
    loadDefaultModels(forceRefresh = false): Observable<GetDefaultModelsResponse | null> {
        if (!forceRefresh) {
            if (this.isDefaultModelsLoaded()) {
                return of(this.defaultModelsSignal());
            }
            if (this.pendingLoad) {
                return this.pendingLoad;
            }
        }

        return this.startLoad();
    }

    updateDefaultModels(data: UpdateDefaultModelsRequest): Observable<GetDefaultModelsResponse> {
        return this.defaultModelsApiService
            .updateDefaultModels(data)
            .pipe(tap((updated) => this.updateModelsInStorage(updated)));
    }

    /** Stores defaults the server returned from a change; a load still in flight holds older data and is dropped. */
    updateModelsInStorage(updated: GetDefaultModelsResponse): void {
        this.dropPendingLoad();
        this.storeModels(updated);
    }

    /**
     * Fetches the defaults again after the server changed them itself, e.g. cleared the roles of a permanently deleted
     * config. The cache counts as outdated from the subscription on, so a failed reload leaves the next
     * `loadDefaultModels()` to fetch them.
     */
    reloadDefaultModels(): Observable<GetDefaultModelsResponse | null> {
        return defer(() => {
            this.markDefaultModelsOutdated();
            return this.loadDefaultModels(true);
        });
    }

    /** For a change made while no defaults are on screen: the next `loadDefaultModels()` fetches them. */
    markDefaultModelsOutdated(): void {
        this.dropPendingLoad();
        this.modelsLoaded.set(false);
    }

    clear(): void {
        this.dropPendingLoad();
        this.defaultModelsSignal.set(null);
        this.modelsLoaded.set(false);
    }

    /**
     * The request is shared without a ref count: it finishes and fills the cache even when every caller unsubscribed.
     * It is forgotten once it completes or fails, so a failed request is retried by the next call.
     */
    private startLoad(): Observable<GetDefaultModelsResponse> {
        this.dropPendingLoad();
        const generation = this.loadGeneration;

        const load: Observable<GetDefaultModelsResponse> = this.defaultModelsApiService.getDefaultModels().pipe(
            tap((models) => {
                if (generation === this.loadGeneration) {
                    this.storeModels(models);
                }
            }),
            finalize(() => {
                if (this.pendingLoad === load) {
                    this.pendingLoad = null;
                }
            }),
            shareReplay({ bufferSize: 1, refCount: false })
        );

        this.pendingLoad = load;
        return load;
    }

    private dropPendingLoad(): void {
        this.pendingLoad = null;
        this.loadGeneration++;
    }

    private storeModels(models: GetDefaultModelsResponse): void {
        this.defaultModelsSignal.set(models);
        this.modelsLoaded.set(true);
    }
}
