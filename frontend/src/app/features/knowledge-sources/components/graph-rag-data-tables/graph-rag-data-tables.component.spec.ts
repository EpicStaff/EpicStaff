// Pins the table queries the graph data-tables view sends as the user picks tables, pages, searches and follows
// cross-table filters. Component layer: rendered in a host against HttpTestingController, driven through the DOM.
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { ConfigService } from '../../../../services/config';
import { GraphTableData, GraphTableSummaryItem } from '../../models/graph-visualization.model';
import { GraphRagLinkPairsStorageService } from '../../services/graph-rag-link-pairs-storage.service';
import { GraphRagLinkedToPickerComponent } from '../graph-rag-linked-to-picker/graph-rag-linked-to-picker.component';
import { LinkedToTargetType } from '../graph-rag-linked-to-picker/linked-to-targets';
import { GraphRagDataTablesComponent, GraphRagPendingOpenIn } from './graph-rag-data-tables.component';

const API_URL = 'http://api.test/api/';
const RAG_ID = 42;
const SUMMARY_URL = `${API_URL}graph-rag/${RAG_ID}/table-summary/`;
// No rag id: the link-pairs matrix is a static per-service response.
const LINK_PAIRS_URL = `${API_URL}graph-rag/table-link-pairs/`;

/** Allowed targets covering every subject table used in these tests. */
const DEFAULT_LINK_PAIRS: Record<string, string[]> = {
    entities: ['relationships', 'communities', 'community_reports', 'text_units', 'documents', 'covariates'],
    relationships: ['entities', 'communities', 'community_reports', 'text_units', 'documents', 'covariates'],
    communities: ['entities', 'relationships', 'community_reports', 'text_units', 'documents', 'covariates'],
    community_reports: ['entities', 'relationships', 'communities', 'text_units', 'documents', 'covariates'],
    text_units: ['entities', 'relationships', 'communities', 'community_reports', 'documents', 'covariates'],
    documents: ['entities', 'relationships', 'communities', 'community_reports', 'text_units', 'covariates'],
    covariates: ['entities', 'relationships', 'communities', 'community_reports', 'text_units', 'documents'],
};

function tableUrl(table: string, query = 'page=1&page_size=10'): string {
    return `${API_URL}graph-rag/${RAG_ID}/tables/${table}/?${query}`;
}

function buildTableData(overrides: Partial<GraphTableData> = {}): GraphTableData {
    return {
        columns: ['id', 'title', 'type', 'description', 'degree'],
        rows: [
            { id: 'e1', title: 'Entity 1', type: 'PERSON', description: 'Desc 1', degree: 3 },
            { id: 'e2', title: 'Entity 2', type: 'ORG', description: 'Desc 2', degree: 5 },
        ],
        total: 2,
        page: 1,
        page_size: 10,
        ...overrides,
    };
}

const SUMMARY: GraphTableSummaryItem[] = [
    { name: 'entities', label: 'Entities', count: 37 },
    { name: 'relationships', label: 'Relationships', count: 12 },
    { name: 'communities', label: 'Communities', count: 4 },
    { name: 'community_reports', label: 'Community reports', count: 4 },
];
const REPORT_ROW = { id: 'cr1', community: 7, title: 'Report 7', summary: 'About 7' };

// jsdom has no ResizeObserver; the select's overflow-tooltip directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

@Component({
    template: `<app-graph-rag-data-tables
        [ragId]="ragId"
        [pendingOpenIn]="pendingOpenIn()"
    />`,
    imports: [GraphRagDataTablesComponent],
})
class TestHostComponent {
    ragId = RAG_ID;
    pendingOpenIn = signal<GraphRagPendingOpenIn | null>(null);
}

describe('GraphRagDataTablesComponent', () => {
    let fixture: ComponentFixture<TestHostComponent>;
    let httpMock: HttpTestingController;
    let host: HTMLElement;

    /** Flushes the table summary and link pairs, then the request for the first table, entities. */
    function flushInit(tableData: GraphTableData = buildTableData()): void {
        httpMock.expectOne(SUMMARY_URL).flush(SUMMARY);
        httpMock.expectOne(LINK_PAIRS_URL).flush(DEFAULT_LINK_PAIRS);
        httpMock.expectOne(tableUrl('entities')).flush(tableData);
        fixture.detectChanges();
    }

    function clickPage(page: string): void {
        Array.from(host.querySelectorAll<HTMLButtonElement>('.data-tables__pager-btn'))
            .find((button) => button.textContent?.trim() === page)!
            .click();
        fixture.detectChanges();
    }

    function clickSidebarCard(label: string): void {
        Array.from(host.querySelectorAll<HTMLButtonElement>('.data-tables__card-button'))
            .find((card) => card.textContent?.includes(label))!
            .click();
        fixture.detectChanges();
    }

    function chooseRowsPerPage(value: string): void {
        // "Rows per page" is an `<app-input-number>` with `commitOnBlur` — the value only commits when the
        // native input receives a `blur` event.
        const input = host.querySelector<HTMLInputElement>('.data-tables__page-size-input input')!;
        input.value = value;
        input.dispatchEvent(new Event('blur'));
        fixture.detectChanges();
    }

    /** Types into the toolbar search; the caller must have enabled fake timers. */
    function typeSearch(term: string): void {
        const input = host.querySelector<HTMLInputElement>('.search__input')!;
        input.value = term;
        input.dispatchEvent(new Event('input'));
        vi.advanceTimersByTime(300);
        fixture.detectChanges();
    }

    /** The linked-to picker's own spec pins how a row is picked; here only its selection matters. */
    function pickLinkedTo(type: LinkedToTargetType, id: string): void {
        const picker = fixture.debugElement.query(By.directive(GraphRagLinkedToPickerComponent))
            .componentInstance as GraphRagLinkedToPickerComponent;
        picker.picked.emit({ type, id });
        fixture.detectChanges();
    }

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        await TestBed.configureTestingModule({
            imports: [TestHostComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
            ],
        }).compileComponents();

        // The link-pairs store is providedIn: root and caches per session; reset so each test
        // starts with an empty cache and re-issues the request on init.
        TestBed.inject(GraphRagLinkPairsStorageService).resetForTesting();

        fixture = TestBed.createComponent(TestHostComponent);
        httpMock = TestBed.inject(HttpTestingController);
        host = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    });

    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    describe('tables and pages', () => {
        it('loads the first table that has data', () => {
            httpMock.expectOne(SUMMARY_URL).flush([
                { name: 'documents', label: 'Documents', count: 0 },
                { name: 'entities', label: 'Entities', count: 5 },
            ]);
            httpMock.expectOne(LINK_PAIRS_URL).flush(DEFAULT_LINK_PAIRS);

            httpMock.expectOne(tableUrl('entities')).flush(buildTableData());
        });

        it('loads the first page of a table the user switches to', () => {
            flushInit(buildTableData({ total: 25 }));
            clickPage('2');
            httpMock.expectOne(tableUrl('entities', 'page=2&page_size=10')).flush(buildTableData({ total: 25 }));
            fixture.detectChanges();

            clickSidebarCard('Relationships');

            httpMock.expectOne(tableUrl('relationships')).flush(buildTableData());
        });

        it('loads the next page from the Next button', () => {
            flushInit(buildTableData({ total: 25 }));

            host.querySelector<HTMLButtonElement>('.data-tables__pager-btn--nav[aria-label="Next page"]')!.click();
            fixture.detectChanges();

            httpMock
                .expectOne(tableUrl('entities', 'page=2&page_size=10'))
                .flush(buildTableData({ page: 2, total: 25 }));
        });

        it('goes back to page 1 with the chosen page size when the rows per page change', () => {
            flushInit(buildTableData({ total: 50 }));
            clickPage('3');
            httpMock.expectOne(tableUrl('entities', 'page=3&page_size=10')).flush(buildTableData({ total: 50 }));
            fixture.detectChanges();

            chooseRowsPerPage('25');

            httpMock
                .expectOne(tableUrl('entities', 'page=1&page_size=25'))
                .flush(buildTableData({ page_size: 25, total: 50 }));
        });
    });

    describe('search', () => {
        beforeEach(() => vi.useFakeTimers());
        afterEach(() => vi.useRealTimers());

        it('sends the trimmed term', () => {
            flushInit();

            typeSearch('  Entity  ');

            httpMock.expectOne(tableUrl('entities', 'page=1&page_size=10&search=Entity')).flush(buildTableData());
        });

        it('searches again with the same term after switching tables', () => {
            flushInit();
            typeSearch('alpha');
            httpMock.expectOne(tableUrl('entities', 'page=1&page_size=10&search=alpha')).flush(buildTableData());
            fixture.detectChanges();

            clickSidebarCard('Relationships');
            httpMock.expectOne(tableUrl('relationships')).flush(buildTableData());
            fixture.detectChanges();

            typeSearch('alpha');
            httpMock.expectOne(tableUrl('relationships', 'page=1&page_size=10&search=alpha')).flush(buildTableData());
        });

        it('keeps the linked-to filter when the user searches inside it', () => {
            flushInit();
            pickLinkedTo('entities', 'ent-1');
            httpMock
                .expectOne(tableUrl('entities', 'page=1&page_size=10&linked_to_type=entities&linked_to_id=ent-1'))
                .flush(buildTableData());
            fixture.detectChanges();

            typeSearch('alpha');

            httpMock
                .expectOne(
                    tableUrl('entities', 'page=1&page_size=10&search=alpha&linked_to_type=entities&linked_to_id=ent-1')
                )
                .flush(buildTableData());
        });
    });

    describe('cross-table filters', () => {
        it("filters by the picked linked-to row, replaces it with the report's community, and Back drops the filter", () => {
            flushInit();
            clickSidebarCard('Community reports');
            httpMock.expectOne(tableUrl('community_reports')).flush(buildTableData({ rows: [REPORT_ROW], total: 1 }));
            fixture.detectChanges();

            pickLinkedTo('entities', 'ent-1');
            httpMock
                .expectOne(
                    tableUrl('community_reports', 'page=1&page_size=10&linked_to_type=entities&linked_to_id=ent-1')
                )
                .flush(buildTableData({ rows: [REPORT_ROW], total: 1 }));
            fixture.detectChanges();

            host.querySelector<HTMLElement>('[role="gridcell"][aria-label="Open community"]')!.click();
            fixture.detectChanges();
            httpMock
                .expectOne(tableUrl('communities', 'page=1&page_size=10&filter_column=community&filter_value=7'))
                .flush(buildTableData());
            fixture.detectChanges();

            host.querySelector<HTMLButtonElement>('.data-tables__breadcrumb-back')!.click();
            fixture.detectChanges();
            httpMock.expectOne(tableUrl('communities')).flush(buildTableData());
        });

        it('drops the linked-to filter when another table is selected', () => {
            flushInit();
            pickLinkedTo('relationships', 'abc-123');
            httpMock
                .expectOne(
                    tableUrl('entities', 'page=1&page_size=10&linked_to_type=relationships&linked_to_id=abc-123')
                )
                .flush(buildTableData());
            fixture.detectChanges();

            clickSidebarCard('Relationships');

            httpMock.expectOne(tableUrl('relationships')).flush(buildTableData());
        });

        it('opens the subject table filtered by the pending Open-in target once the summary loads', () => {
            // Set before the in-flight summary is flushed, as the tabbed view does when it switches tabs.
            fixture.componentInstance.pendingOpenIn.set({
                subject: 'communities',
                linkedToType: 'entities',
                linkedToId: 'ent-42',
            });
            fixture.detectChanges();

            httpMock.expectOne(SUMMARY_URL).flush(SUMMARY);
            httpMock.expectOne(LINK_PAIRS_URL).flush(DEFAULT_LINK_PAIRS);
            httpMock
                .expectOne(tableUrl('communities', 'page=1&page_size=10&linked_to_type=entities&linked_to_id=ent-42'))
                .flush(buildTableData());
        });
    });
});
