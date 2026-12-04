import { inject, Injectable, signal } from '@angular/core';
import { StorageService } from '@shared/services';
import { defer, Observable, of, tap } from 'rxjs';

import { GetDefaultModelsResponse, UpdateDefaultModelsRequest } from '../models/default-models.model';
import { DefaultModelsService } from './default-models.service';

@Injectable({ providedIn: 'root' })
export class DefaultModelsStorageService implements StorageService {
    private readonly defaultModelsApiService = inject(DefaultModelsService);

    private defaultModelsSignal = signal<GetDefaultModelsResponse | null>(null);
    private modelsLoaded = signal<boolean>(false);

    public readonly defaultModels = this.defaultModelsSignal.asReadonly();
    public readonly isDefaultModelsLoaded = this.modelsLoaded.asReadonly();

    loadDefaultModels(forceRefresh = false): Observable<GetDefaultModelsResponse | null> {
        if (this.isDefaultModelsLoaded() && !forceRefresh) {
            return of(this.defaultModelsSignal());
        }

        return this.defaultModelsApiService
            .getDefaultModels()
            .pipe(tap((models) => this.updateModelsInStorage(models)));
    }

    updateDefaultModels(data: UpdateDefaultModelsRequest): Observable<GetDefaultModelsResponse> {
        return this.defaultModelsApiService
            .updateDefaultModels(data)
            .pipe(tap((updated) => this.updateModelsInStorage(updated)));
    }

    updateModelsInStorage(updated: GetDefaultModelsResponse): void {
        this.defaultModelsSignal.set(updated);
        this.modelsLoaded.set(true);
    }

    /**
     * Fetches the defaults again after the server changed them itself, e.g. cleared the roles of a deleted config.
     * The cache counts as outdated from the subscription on, so a failed reload leaves the next `loadDefaultModels()`
     * to fetch them.
     */
    reloadDefaultModels(): Observable<GetDefaultModelsResponse | null> {
        return defer(() => {
            this.markDefaultModelsOutdated();
            return this.loadDefaultModels(true);
        });
    }

    /** For a change made while no defaults are on screen: the next `loadDefaultModels()` fetches them. */
    markDefaultModelsOutdated(): void {
        this.modelsLoaded.set(false);
    }

    clear(): void {
        this.defaultModelsSignal.set(null);
        this.modelsLoaded.set(false);
    }
}
