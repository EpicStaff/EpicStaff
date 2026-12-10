// Pins what the graph visualization requests as the user searches and changes the displayed entity count, and the
// single retry of a 5XX load.
// Component layer: rendered in a host against HttpTestingController with a fake scene service (no WebGL in jsdom).
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, Injectable } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../../services/config';
import { GraphVisualizationData } from '../../models/graph-visualization.model';
import { GraphRagLinkPairsStorageService } from '../../services/graph-rag-link-pairs-storage.service';
import { GraphRagVisualizationComponent } from './graph-rag-visualization.component';
import { GraphSceneService } from './graph-scene.service';

const API_URL = 'http://api.test/api/';
const VISUALIZATION_URL = `${API_URL}graph-rag/42/visualization/`;
const INITIAL_REQUEST_URL = `${VISUALIZATION_URL}?max_entities=200`;
const LINK_PAIRS_URL = `${API_URL}graph-rag/table-link-pairs/`;

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function buildVisualizationData(entityCount = 3, totalEntities = entityCount): GraphVisualizationData {
    const entities = Array.from({ length: entityCount }, (_, index) => ({
        id: `e${index}`,
        title: `Entity ${index}`,
        type: index % 2 === 0 ? 'PERSON' : 'ORG',
        degree: index + 1,
        community_ids: ['c0'],
    }));
    return {
        entities,
        relationships: [{ id: 'r0', source: 'Entity 0', target: 'Entity 1', weight: 1.0 }],
        total_entities: totalEntities,
        total_relationships: 1,
    };
}

/** WebGL is not available in the test DOM: the 3D libraries never finish loading, so no renderer is created. */
@Injectable()
class FakeGraphSceneService extends GraphSceneService {
    override loadDependencies(): Promise<void> {
        return new Promise<void>(() => {});
    }

    override dispose(): void {}
}

@Component({
    template: `<app-graph-rag-visualization [ragId]="ragId" />`,
    imports: [GraphRagVisualizationComponent],
})
class TestHostComponent {
    ragId = 42;
}

describe('GraphRagVisualizationComponent', () => {
    let fixture: ComponentFixture<TestHostComponent>;
    let httpMock: HttpTestingController;

    function query(selector: string): HTMLElement | null {
        return (fixture.nativeElement as HTMLElement).querySelector(selector);
    }

    function flushInitial(data: GraphVisualizationData = buildVisualizationData()): void {
        httpMock.expectOne(INITIAL_REQUEST_URL).flush(data);
        fixture.detectChanges();
    }

    /** Types into the toolbar search field without letting the debounce elapse. */
    function typeSearch(term: string): void {
        const input = query('.search__input') as HTMLInputElement;
        input.value = term;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    /** Types into the toolbar search field and lets the debounce elapse. */
    function search(term: string): void {
        typeSearch(term);
        vi.advanceTimersByTime(300);
    }

    /** Types a number into the "Displayed Entities" field and leaves it, which commits the value. */
    function enterDisplayedEntities(value: string): void {
        const input = query('.visualization__slider .slider-stepper__value-input') as HTMLInputElement;
        input.value = value;
        input.dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    function expectVisualizationRequest(params: Record<string, string | null>) {
        return httpMock.expectOne(
            (request) =>
                request.url === VISUALIZATION_URL &&
                Object.entries(params).every(([key, value]) => request.params.get(key) === value)
        );
    }

    beforeEach(async () => {
        localStorage.clear();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        await TestBed.configureTestingModule({
            imports: [TestHostComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
            ],
        })
            .overrideComponent(GraphRagVisualizationComponent, {
                set: { providers: [{ provide: GraphSceneService, useClass: FakeGraphSceneService }] },
            })
            .compileComponents();

        // The link-pairs store caches per session; reset so each test starts with an empty cache.
        TestBed.inject(GraphRagLinkPairsStorageService).resetForTesting();

        fixture = TestBed.createComponent(TestHostComponent);
        httpMock = TestBed.inject(HttpTestingController);
        fixture.detectChanges();

        httpMock.expectOne(LINK_PAIRS_URL).flush({});
    });

    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
        vi.useRealTimers();
    });

    it('splits a request for more entities than one page allows into parallel page requests', () => {
        flushInitial(buildVisualizationData(200, 5000));

        enterDisplayedEntities('5000');

        // 5000 exceeds the 1000-entity page limit, so the fetch is split across the 5 allowed parallel pages.
        for (let page = 0; page < 5; page++) {
            expectVisualizationRequest({ max_entities: '1000', page: String(page), page_count: '5' }).flush(
                buildVisualizationData(200, 5000)
            );
        }
    });

    it('never requests fewer than one entity', () => {
        flushInitial();

        enterDisplayedEntities('0');

        expectVisualizationRequest({ max_entities: '1' }).flush(buildVisualizationData(1));
    });

    it('retries a 5XX load once after a 300ms backoff, then shows the error', () => {
        vi.useFakeTimers();
        httpMock.expectOne(INITIAL_REQUEST_URL).flush(
            {
                type: 'server_error',
                errors: [{ code: 'unknown', detail: 'unavailable', attr: null, context: null }],
            },
            { status: 503, statusText: 'Service Unavailable' }
        );
        vi.advanceTimersByTime(299);
        httpMock.expectNone(INITIAL_REQUEST_URL);

        vi.advanceTimersByTime(1);
        httpMock.expectOne(INITIAL_REQUEST_URL).flush(
            {
                type: 'server_error',
                errors: [{ code: 'unknown', detail: 'unavailable', attr: null, context: null }],
            },
            { status: 503, statusText: 'Service Unavailable' }
        );
        fixture.detectChanges();

        expect(query('app-fetch-error-state')).not.toBeNull();
    });

    it('does not retry a 4XX load', () => {
        vi.useFakeTimers();
        httpMock.expectOne(INITIAL_REQUEST_URL).flush(
            {
                type: 'client_error',
                errors: [{ code: 'not_found', detail: 'GraphRag not found', attr: null, context: null }],
            },
            { status: 404, statusText: 'Not Found' }
        );
        vi.advanceTimersByTime(300);
        fixture.detectChanges();

        httpMock.expectNone(INITIAL_REQUEST_URL);
        expect(query('app-fetch-error-state')).not.toBeNull();
    });

    it('searches only for the settled term, and not again when it settles on the term already searched', () => {
        vi.useFakeTimers();
        flushInitial();

        typeSearch('a');
        vi.advanceTimersByTime(100);
        search('ab');
        expectVisualizationRequest({ search: 'ab' }).flush(buildVisualizationData(1));

        // Edited and changed back within the debounce window: the settled term is unchanged.
        typeSearch('abx');
        vi.advanceTimersByTime(100);
        search('ab');

        httpMock.expectNone((request) => request.url === VISUALIZATION_URL);
    });

    it('searches with the trimmed term, keeps it when the entity count changes, and drops it when blanked', () => {
        vi.useFakeTimers();
        flushInitial();

        search('  test query  ');
        expectVisualizationRequest({ search: 'test query', max_entities: '3' }).flush(buildVisualizationData(2));
        fixture.detectChanges();

        enterDisplayedEntities('2');
        expectVisualizationRequest({ search: 'test query', max_entities: '2' }).flush(buildVisualizationData(2));
        fixture.detectChanges();

        search('   ');
        expectVisualizationRequest({ search: null }).flush(buildVisualizationData(2));
    });
});
