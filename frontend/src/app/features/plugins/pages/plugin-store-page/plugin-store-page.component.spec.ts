import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ApiGetRequest } from '../../../../core/models/api-request.model';
import { ConfigService } from '../../../../services/config';
import { PluginStoreListing } from '../../models/market.model';
import { buildStoreListing } from '../../testing/plugin-fixtures';
import { PluginStorePageComponent } from './plugin-store-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const STORE_URL = '/api/admin/plugin-store/';

function storePage(listings: PluginStoreListing[], count = listings.length): ApiGetRequest<PluginStoreListing> {
    return { count, next: null, previous: null, results: listings };
}

describe('PluginStorePageComponent', () => {
    let fixture: ComponentFixture<PluginStorePageComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function expectStoreRequest(): TestRequest {
        return http.expectOne((candidate) => candidate.url === STORE_URL);
    }

    /** Each row as "name | version | source". */
    function rows(): string[] {
        return Array.from(element.querySelectorAll('.table-body .table-row')).map((row) =>
            [
                text(row.querySelector('.store__text--strong')),
                text(row.querySelector('.store__version')),
                text(row.querySelector('.store__source')),
            ].join(' | ')
        );
    }

    function render(): void {
        fixture = TestBed.createComponent(PluginStorePageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            imports: [PluginStorePageComponent],
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    // No test may leave a request unanswered or send one it did not expect.
    afterEach(() => {
        vi.unstubAllGlobals();
        try {
            http.verify();
        } finally {
            // A failed verify must not leave the module standing for the next test.
            TestBed.resetTestingModule();
        }
    });

    it('lists each plugin with its version and source, once per source that lists it', () => {
        render();
        const request = expectStoreRequest();
        request.flush(
            storePage([
                buildStoreListing(),
                buildStoreListing({ source: { id: 5, name: 'Beacon market' }, version: '1.3.0-rc.1' }),
                buildStoreListing({ plugin_identifier: 'atlas', name: 'Atlas', summary: '', version: '0.4.2' }),
            ])
        );
        fixture.detectChanges();

        expect(request.request.method).toBe('GET');
        expect(request.request.params.get('page')).toBe('1');
        expect(request.request.params.get('page_size')).toBe('50');
        expect(rows()).toEqual([
            'Weather | 1.2.0 | Acme market',
            'Weather | 1.3.0-rc.1 | Beacon market',
            'Atlas | 0.4.2 | Acme market',
        ]);
        expect(text(element.querySelector('.count-label'))).toBe('3 plugins');
    });

    it('asks for the page chosen', () => {
        render();
        expectStoreRequest().flush(storePage([buildStoreListing()], 120));
        fixture.detectChanges();

        element.querySelector<HTMLButtonElement>('button[aria-label="Page 2"]')!.click();
        fixture.detectChanges();
        const second = expectStoreRequest();
        second.flush(storePage([buildStoreListing({ plugin_identifier: 'atlas', name: 'Atlas' })], 120));
        fixture.detectChanges();

        expect(second.request.params.get('page')).toBe('2');
        expect(rows()).toEqual(['Atlas | 1.2.0 | Acme market']);
    });

    it.each([
        [50, false],
        [51, true],
    ])('with %i plugins in all, shows pagination: %s', (count, shown) => {
        render();
        expectStoreRequest().flush(storePage([buildStoreListing()], count));
        fixture.detectChanges();

        expect(element.querySelector('app-pagination-controls') !== null).toBe(shown);
    });

    it('goes back to the first page on Retry after a later page failed to load', () => {
        render();
        expectStoreRequest().flush(storePage([buildStoreListing()], 120));
        fixture.detectChanges();
        element.querySelector<HTMLButtonElement>('button[aria-label="Page 3"]')!.click();
        fixture.detectChanges();
        expectStoreRequest().flush('Bad gateway', { status: 502, statusText: 'Bad Gateway' });
        fixture.detectChanges();

        element.querySelector<HTMLButtonElement>('[role="alert"] button')!.click();
        fixture.detectChanges();
        const retried = expectStoreRequest();
        retried.flush(storePage([buildStoreListing()], 40));
        fixture.detectChanges();

        expect(retried.request.params.get('page')).toBe('1');
        expect(rows()).toEqual(['Weather | 1.2.0 | Acme market']);
    });

    it('points to the sources while no source lists a plugin', () => {
        render();
        expectStoreRequest().flush(storePage([]));
        fixture.detectChanges();

        expect(text(element.querySelector('.store__empty-title'))).toBe('No plugins in the Store yet');
        expect(element.querySelector('a.store__link')!.getAttribute('href')).toBe('/sources');
    });

    it('says the Store could not load, and loads it again on Retry', () => {
        render();
        expectStoreRequest().flush('Bad gateway', { status: 502, statusText: 'Bad Gateway' });
        fixture.detectChanges();

        expect(text(element.querySelector('[role="alert"] span'))).toBe("Couldn't load the Store.");
        expect(element.querySelector('.store__empty-title')).toBeNull();

        element.querySelector<HTMLButtonElement>('[role="alert"] button')!.click();
        fixture.detectChanges();
        expectStoreRequest().flush(storePage([buildStoreListing()]));
        fixture.detectChanges();

        expect(element.querySelector('[role="alert"]')).toBeNull();
        expect(rows()).toEqual(['Weather | 1.2.0 | Acme market']);
    });
});
