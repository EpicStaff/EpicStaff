import { HttpErrorResponse } from '@angular/common/http';
import { inject, Injectable, signal } from '@angular/core';
import { catchError, Observable, of, shareReplay, tap } from 'rxjs';

import { StorageService } from '../storage-service.interface';
import {
    BinnedModelConfig,
    BinnedModelConfigKind,
    BinnedModelConfigsApiService,
} from './binned-model-configs-api.service';

export type { BinnedModelConfig, BinnedModelConfigKind } from './binned-model-configs-api.service';

type NamesByKind = Partial<Record<BinnedModelConfigKind, ReadonlyMap<number, string>>>;

/**
 * Names of the model configurations in the recycle bin: what uses one stays linked to it until it's purged, so a
 * picker names it instead of looking empty.
 */
@Injectable({ providedIn: 'root' })
export class BinnedModelConfigsService implements StorageService {
    private readonly api = inject(BinnedModelConfigsApiService);

    private readonly names = signal<NamesByKind>({});
    /** The one request per kind, kept after it answered. `clear()` forgets it, so its late answer is dropped. */
    private readonly loads = new Map<BinnedModelConfigKind, Observable<unknown>>();
    /** What `add()` named since the kind's last request was sent: its answer may not list them yet. */
    private readonly addedSinceLoad = new Map<BinnedModelConfigKind, BinnedModelConfig[]>();

    /**
     * Loads the kind's names once, or again with `forceRefresh`: send that beside a forced reload of the live configs,
     * so that both lists are of the same age. The answer replaces the names. It completes without an error when it
     * fails. While voice is off the server has no bins for the voice kinds: their callers show only with voice on.
     */
    load(kind: BinnedModelConfigKind, forceRefresh = false): Observable<unknown> {
        const known = this.loads.get(kind);
        if (known && !forceRefresh) return known;

        this.addedSinceLoad.set(kind, []);
        const load$: Observable<unknown> = this.api.getBinnedConfigs(kind).pipe(
            tap((configs) => {
                if (this.loads.get(kind) !== load$) return;
                const current = [...configs, ...(this.addedSinceLoad.get(kind) ?? [])];
                this.names.update((names) => ({ ...names, [kind]: namesById(current) }));
            }),
            catchError((error: HttpErrorResponse) => {
                // A role without access stays without it; after any other failure the next picker asks again.
                if (error.status !== 403 && this.loads.get(kind) === load$) this.loads.delete(kind);
                return of([]);
            }),
            shareReplay({ bufferSize: 1, refCount: false })
        );
        this.loads.set(kind, load$);
        return load$;
    }

    /** The binned configuration's name; null when it is not in the bin. */
    nameOf(kind: BinnedModelConfigKind, id: number | null | undefined): string | null {
        return id == null ? null : (this.names()[kind]?.get(id) ?? null);
    }

    /** How a binned configuration is shown where it is still selected; null when it is not in the bin. */
    labelOf(kind: BinnedModelConfigKind, id: number | null | undefined): string | null {
        const name = this.nameOf(kind, id);
        return name === null ? null : `${name} (in the recycle bin)`;
    }

    /**
     * What a select adds to its live options so that a binned selection shows its name. Disabled: it can't be picked,
     * as a new link to a binned configuration is refused.
     */
    selectedItems(
        kind: BinnedModelConfigKind,
        selectedId: number | null | undefined
    ): { name: string; value: number; disabled: true }[] {
        const name = this.labelOf(kind, selectedId);
        return name === null || selectedId == null ? [] : [{ name, value: selectedId, disabled: true }];
    }

    add(kind: BinnedModelConfigKind, items: BinnedModelConfig[]): void {
        this.addedSinceLoad.get(kind)?.push(...items);
        this.names.update((names) => ({
            ...names,
            [kind]: new Map([...(names[kind] ?? []), ...namesById(items)]),
        }));
    }

    clear(): void {
        this.names.set({});
        this.loads.clear();
        this.addedSinceLoad.clear();
    }
}

function namesById(configs: BinnedModelConfig[]): Map<number, string> {
    return new Map(configs.map(({ id, name }) => [id, name]));
}
