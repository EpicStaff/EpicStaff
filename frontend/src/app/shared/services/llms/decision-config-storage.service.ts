import { inject, Injectable, signal } from '@angular/core';
import { BulkDeleteResponse, BulkDeleteTarget, DecisionConfig, DecisionConfigWrite } from '@shared/models';
import { finalize, Observable, of, tap } from 'rxjs';
import { shareReplay } from 'rxjs/operators';

import { StorageService } from '../app-storage.service';
import { DecisionConfigService } from './decision-config.service';

@Injectable({ providedIn: 'root' })
export class DecisionConfigStorageService implements StorageService, BulkDeleteTarget {
    private readonly api = inject(DecisionConfigService);

    private configsRequest$?: Observable<DecisionConfig[]>;
    private readonly configsSignal = signal<DecisionConfig[]>([]);
    private readonly configsLoaded = signal<boolean>(false);

    public readonly configs = this.configsSignal.asReadonly();
    public readonly isConfigsLoaded = this.configsLoaded.asReadonly();

    getAllConfigs(forceRefresh = false): Observable<DecisionConfig[]> {
        if (this.configsLoaded() && !forceRefresh) return of(this.configsSignal());
        if (this.configsRequest$ && !forceRefresh) return this.configsRequest$;

        this.configsRequest$ = this.api.getAll().pipe(
            tap((configs) => {
                this.configsSignal.set(configs);
                this.configsLoaded.set(true);
            }),
            finalize(() => {
                this.configsRequest$ = undefined;
            }),
            shareReplay(1)
        );
        return this.configsRequest$;
    }

    createConfig(data: DecisionConfigWrite): Observable<DecisionConfig> {
        return this.api
            .create(data)
            .pipe(tap((config) => this.configsSignal.update((configs) => [config, ...configs])));
    }

    updateConfig(id: number, data: Partial<DecisionConfigWrite>): Observable<DecisionConfig> {
        return this.api
            .update(id, data)
            .pipe(
                tap((updated) =>
                    this.configsSignal.update((configs) =>
                        configs.some((config) => config.id === updated.id)
                            ? configs.map((config) => (config.id === updated.id ? updated : config))
                            : [updated, ...configs]
                    )
                )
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
        this.configsSignal.update((configs) => configs.filter((config) => !idSet.has(config.id)));
    }

    clear(): void {
        this.configsSignal.set([]);
        this.configsLoaded.set(false);
        this.configsRequest$ = undefined;
    }
}
