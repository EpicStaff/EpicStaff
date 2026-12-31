import { inject, Injectable, Injector, signal, WritableSignal } from '@angular/core';
import { StorageService } from '@shared/services';
import { catchError, Observable, of, Subscription } from 'rxjs';

import { AgentDefinitionsApiService } from '../../features/agent-definitions/services/agent-definitions-api.service';
import { FlowsApiService } from '../../features/flows/services/flows-api.service';
import { CollectionsApiService } from '../../features/knowledge-sources/services/collections-api.service';

/** The kinds a node references by id whose lists the backend filters by View. */
type VisibleReferenceKind = 'agent' | 'flow' | 'collection';

/**
 * The agents, flows and knowledge collections the user can see, by id. A node referencing an item outside them
 * references one the user can't see: a new node (a paste, a move into another flow) can't be given it.
 * The flow page loads them with every load of the flow (open, refresh, reload after another user's save), so they
 * are as fresh as the names the nodes carry. A kind not loaded (yet, or after a failed load) judges nothing hidden:
 * the backend still refuses such a reference on save. Cleared on logout (`APP_STORAGE`).
 */
// ponytail: an item made visible since the last load of the flow (shared in another tab) counts as hidden until the
// next load. Reload at the gesture if that matters.
@Injectable({ providedIn: 'root' })
export class VisibleReferencesStore implements StorageService {
    // Resolved on load only: everything that asks `isHidden` (the read-only service, so every node panel) would
    // otherwise need the HTTP stack of three features.
    private readonly injector = inject(Injector);

    private readonly visibleIds: Record<VisibleReferenceKind, WritableSignal<ReadonlySet<number> | null>> = {
        agent: signal(null),
        flow: signal(null),
        collection: signal(null),
    };

    private loading = new Subscription();

    /** Forgets the lists, then reads them again; an answer to an earlier load is dropped. */
    public load(): void {
        this.clear();
        const api = <T>(token: new (...args: never[]) => T): T => this.injector.get(token);
        this.loadIds('agent', api(AgentDefinitionsApiService).getAgentDefinitions(), (agent) => agent.id);
        this.loadIds('flow', api(FlowsApiService).getGraphsLight(), (flow) => flow.id);
        this.loadIds(
            'collection',
            api(CollectionsApiService).getCollections(),
            (collection) => collection.collection_id
        );
    }

    public clear(): void {
        this.loading.unsubscribe();
        this.loading = new Subscription();
        Object.values(this.visibleIds).forEach((ids) => ids.set(null));
    }

    /** Whether the user can't see this item: its kind is loaded and lacks it. */
    public isHidden(kind: VisibleReferenceKind, id: number): boolean {
        const ids = this.visibleIds[kind]();
        return ids !== null && !ids.has(id);
    }

    private loadIds<T>(kind: VisibleReferenceKind, items$: Observable<T[]>, idOf: (item: T) => number): void {
        this.loading.add(
            items$
                .pipe(catchError(() => of(null)))
                .subscribe((items) => this.visibleIds[kind].set(items ? new Set(items.map(idOf)) : null))
        );
    }
}
