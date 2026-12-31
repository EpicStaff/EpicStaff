import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { AppStorageService } from '@shared/services';

import { provideVisualProgrammingStorages } from '../visual-programming.providers';
import { VisibleReferencesStore } from './visible-references.store';

function page<T>(results: T[]): { count: number; next: null; previous: null; results: T[] } {
    return { count: results.length, next: null, previous: null, results };
}

describe('VisibleReferencesStore', () => {
    let store: VisibleReferencesStore;
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [provideHttpClient(), provideHttpClientTesting(), provideVisualProgrammingStorages()],
        });
        store = TestBed.inject(VisibleReferencesStore);
        http = TestBed.inject(HttpTestingController);
    });

    /** Answers the three list requests of one `load()`: agents and flows by `id`, collections by `collection_id`. */
    function answerLists(agentIds: number[], flowIds: number[], collectionIds: number[]): void {
        http.expectOne((request) => request.url.endsWith('/agent-definitions/')).flush(
            page(agentIds.map((id) => ({ id, name: `agent ${id}` })))
        );
        http.expectOne((request) => request.url.endsWith('/graph-light/')).flush(
            page(flowIds.map((id) => ({ id, name: `flow ${id}` })))
        );
        http.expectOne((request) => request.url.endsWith('/source-collections/')).flush(
            page(
                collectionIds.map((collection_id) => ({
                    collection_id,
                    collection_name: `collection ${collection_id}`,
                }))
            )
        );
    }

    it('judges an item hidden when its loaded list lacks it, reading each list by its own id field', () => {
        store.load();
        answerLists([2], [5], [8]);

        expect([
            store.isHidden('agent', 2),
            store.isHidden('agent', 9),
            store.isHidden('flow', 5),
            store.isHidden('flow', 9),
            store.isHidden('collection', 8),
            store.isHidden('collection', 9),
        ]).toEqual([false, true, false, true, false, true]);
    });

    it('judges nothing hidden while the lists load, or after a list failed to load', () => {
        store.load();

        expect(store.isHidden('agent', 9)).toBe(false);

        http.expectOne((request) => request.url.endsWith('/agent-definitions/')).flush('boom', {
            status: 500,
            statusText: 'Server Error',
        });

        expect(store.isHidden('agent', 9)).toBe(false);
    });

    it('forgets the previous lists when it loads again', () => {
        store.load();
        answerLists([2], [5], [8]);

        store.load();

        expect([store.isHidden('agent', 9), store.isHidden('flow', 9), store.isHidden('collection', 9)]).toEqual([
            false,
            false,
            false,
        ]);
        answerLists([2, 9], [5], [8]);
        expect(store.isHidden('agent', 9)).toBe(false);
    });

    it('forgets the lists on logout, and drops the answers still on their way', () => {
        store.load();
        answerLists([2], [5], [8]);
        store.load();
        const pending = http.match(() => true);

        TestBed.inject(AppStorageService).clearAll();

        expect([store.isHidden('agent', 9), store.isHidden('flow', 9), store.isHidden('collection', 9)]).toEqual([
            false,
            false,
            false,
        ]);
        expect(pending.map((request) => request.cancelled)).toEqual([true, true, true]);
    });
});
