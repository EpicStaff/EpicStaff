// Pins the linked-to picker: what the chosen tab requests (paging, search) and the selection it emits.
// Component layer: rendered in a host against HttpTestingController.
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../../services/config';
import { GraphTableData } from '../../models/graph-visualization.model';
import { GraphRagLinkedToPickerComponent, LinkedToSelection } from './graph-rag-linked-to-picker.component';
import { LinkedToTargetType } from './linked-to-targets';

const API_URL = 'http://api.test/api/';
const RAG_ID = 7;
const PAGE_SIZE = 20;

function tableUrl(table: LinkedToTargetType, query = `page=1&page_size=${PAGE_SIZE}&search_scope=identity`): string {
    return `${API_URL}graph-rag/${RAG_ID}/tables/${table}/?${query}`;
}

/** A page of `count` titled rows whose ids start at `firstIndex`. */
function buildPage(total: number, firstIndex = 0, count = PAGE_SIZE): GraphTableData {
    return {
        columns: ['id', 'title'],
        rows: Array.from({ length: count }, (_, offset) => ({
            id: `row-${firstIndex + offset}`,
            title: `Row ${firstIndex + offset}`,
        })),
        total,
        page: 1,
        page_size: PAGE_SIZE,
    };
}

@Component({
    template: `
        <app-graph-rag-linked-to-picker
            [ragId]="ragId"
            [allowedTargets]="allowed()"
            (picked)="picked.set($event)"
        />
    `,
    imports: [GraphRagLinkedToPickerComponent],
})
class TestHostComponent {
    ragId = RAG_ID;
    allowed = signal<readonly LinkedToTargetType[]>(['entities', 'relationships', 'documents']);
    picked = signal<LinkedToSelection | null>(null);
}

describe('GraphRagLinkedToPickerComponent', () => {
    let fixture: ComponentFixture<TestHostComponent>;
    let httpMock: HttpTestingController;

    function overlayRoot(): HTMLElement | null {
        // The CDK overlay renders into document.body, not the host.
        return document.body.querySelector<HTMLElement>('.linked-to-popover');
    }

    function tabButtons(): HTMLButtonElement[] {
        return Array.from(document.body.querySelectorAll<HTMLButtonElement>('.linked-to-popover__tab'));
    }

    function clickTab(label: string): void {
        tabButtons()
            .find((tab) => tab.textContent?.trim() === label)!
            .click();
        fixture.detectChanges();
    }

    function rowLabels(): string[] {
        return Array.from(document.body.querySelectorAll('.linked-to-popover__row-label')).map(
            (label) => label.textContent?.trim() ?? ''
        );
    }

    function openPicker(): void {
        const host = fixture.nativeElement as HTMLElement;
        host.querySelector<HTMLButtonElement>('button[aria-label="Filter by linked-to row"]')!.click();
        fixture.detectChanges();
    }

    beforeEach(async () => {
        await TestBed.configureTestingModule({
            imports: [TestHostComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
            ],
        }).compileComponents();

        fixture = TestBed.createComponent(TestHostComponent);
        httpMock = TestBed.inject(HttpTestingController);
        fixture.detectChanges();
    });

    afterEach(() => {
        httpMock.verify();
    });

    it('requests the chosen tab and emits that table and the clicked row id, then closes', () => {
        openPicker();
        httpMock.expectOne(tableUrl('entities')).flush(buildPage(3, 0, 3));
        fixture.detectChanges();

        clickTab('Relationships');
        httpMock.expectOne(tableUrl('relationships')).flush({
            ...buildPage(1, 0, 0),
            rows: [{ id: 'r1', source: 'Alice', target: 'Bob' }],
        });
        fixture.detectChanges();
        document.body.querySelector<HTMLButtonElement>('.linked-to-popover__row')!.click();
        fixture.detectChanges();

        expect(fixture.componentInstance.picked()).toEqual({ type: 'relationships', id: 'r1' });
        expect(overlayRoot()).toBeNull();
    });

    it('loads and appends the next page once when the list is scrolled near the bottom', async () => {
        openPicker();
        httpMock.expectOne(tableUrl('entities')).flush(buildPage(100));
        fixture.detectChanges();

        const list = document.body.querySelector<HTMLElement>('.linked-to-popover__list')!;
        Object.defineProperty(list, 'scrollHeight', { configurable: true, value: 1000 });
        Object.defineProperty(list, 'clientHeight', { configurable: true, value: 400 });
        Object.defineProperty(list, 'scrollTop', { configurable: true, value: 600 });
        for (let index = 0; index < 10; index++) {
            list.dispatchEvent(new Event('scroll'));
        }
        await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
        fixture.detectChanges();

        httpMock
            .expectOne(tableUrl('entities', `page=2&page_size=${PAGE_SIZE}&search_scope=identity`))
            .flush(buildPage(100, PAGE_SIZE));
        fixture.detectChanges();

        expect(rowLabels().length).toBe(2 * PAGE_SIZE);
        expect(rowLabels()[PAGE_SIZE]).toBe('Row 20');
    });

    it('replaces the rows with page 1 of the debounced search results', () => {
        vi.useFakeTimers();
        try {
            openPicker();
            httpMock.expectOne(tableUrl('entities')).flush(buildPage(100));
            fixture.detectChanges();

            const searchInput = document.body.querySelector<HTMLInputElement>(
                '.linked-to-popover__search .search__input'
            )!;
            searchInput.value = 'foo';
            searchInput.dispatchEvent(new Event('input'));
            vi.advanceTimersByTime(300);
            fixture.detectChanges();

            httpMock
                .expectOne(tableUrl('entities', `page=1&page_size=${PAGE_SIZE}&search=foo&search_scope=identity`))
                .flush({ ...buildPage(1, 0, 0), rows: [{ id: 'f1', title: 'Foo Corp' }] });
            fixture.detectChanges();

            expect(rowLabels()).toEqual(['Foo Corp']);
        } finally {
            vi.useRealTimers();
        }
    });
});
