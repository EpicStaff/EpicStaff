import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter, Router } from '@angular/router';
import { Subject } from 'rxjs';

import { ApiGetRequest } from '../../../../core/models/api-request.model';
import { ConfigService } from '../../../../services/config';
import {
    PluginReviewDialogData,
    PluginReviewDialogResult,
} from '../../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginStoreInstalled, PluginStoreListing } from '../../models/market.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import {
    buildPackageReview,
    buildPluginDetail,
    buildPluginMarketSourceRef,
    buildStoreListing,
} from '../../testing/plugin-fixtures';
import { PluginStorePageComponent } from './plugin-store-page.component';

/** Stands in for the plugin's page, so a navigation to it has somewhere to land. */
@Component({ template: '' })
class PluginPageStubComponent {}

/** The review dialog: records what it was opened with; the test closes it as the SuperAdmin would. */
class FakePluginDialogs {
    readonly opened: PluginReviewDialogData[] = [];
    private closed = new Subject<PluginReviewDialogResult | undefined>();

    openReview(data: PluginReviewDialogData): Subject<PluginReviewDialogResult | undefined> {
        this.opened.push(data);
        this.closed = new Subject<PluginReviewDialogResult | undefined>();
        return this.closed;
    }

    close(result: PluginReviewDialogResult | undefined): void {
        this.closed.next(result);
        this.closed.complete();
    }
}

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const STORE_URL = '/api/admin/plugin-store/';
const INSTALL_URL = '/api/admin/plugin-store/install/';

function storePage(listings: PluginStoreListing[], count = listings.length): ApiGetRequest<PluginStoreListing> {
    return { count, next: null, previous: null, results: listings };
}

describe('PluginStorePageComponent', () => {
    let fixture: ComponentFixture<PluginStorePageComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogs: FakePluginDialogs;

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

    function expectInstallRequest(): TestRequest {
        return http.expectOne((candidate) => candidate.url === INSTALL_URL);
    }

    function installButton(name: string): HTMLButtonElement | undefined {
        return Array.from(element.querySelectorAll<HTMLButtonElement>('.store__action button')).find((button) =>
            button.getAttribute('aria-label')?.includes(name)
        );
    }

    function actions(): string[] {
        return Array.from(element.querySelectorAll('.table-body .table-row')).map((row) =>
            text(row.querySelector('.store__action'))
        );
    }

    /** The tooltip the named Install button shows on hover and focus; empty for none. */
    function tooltipOf(name: string): string {
        const button = fixture.debugElement
            .queryAll(By.css('.store__action button'))
            .find((candidate) => candidate.attributes['aria-label']?.includes(name))!;
        return button.injector.get(MatTooltip).message;
    }

    function installed(overrides: Partial<PluginStoreInstalled> = {}): PluginStoreInstalled {
        return { version: '1.2.0', market_source_id: 4, state: 'running', ...overrides };
    }

    function status(): string {
        return text(element.querySelector('[role="status"]'));
    }

    function installError(): HTMLElement | null {
        return element.querySelector('.store__install-error');
    }

    /** Renders the Store with the listings given, then clicks Install on the named one. */
    function startInstall(listings: PluginStoreListing[], name: string): TestRequest {
        render();
        expectStoreRequest().flush(storePage(listings));
        fixture.detectChanges();
        installButton(name)!.click();
        fixture.detectChanges();
        return expectInstallRequest();
    }

    function refused(request: TestRequest, statusCode: number, body: Record<string, unknown>): void {
        request.flush({ status_code: statusCode, ...body }, { status: statusCode, statusText: 'Refused' });
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogs = new FakePluginDialogs();
        TestBed.configureTestingModule({
            imports: [PluginStorePageComponent],
            providers: [
                provideRouter([{ path: 'workspace/plugins/:identifier', component: PluginPageStubComponent }]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: PluginDialogsService, useValue: dialogs },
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
    describe('installing', () => {
        const atlas = buildStoreListing({ plugin_identifier: 'atlas', name: 'Atlas', version: '0.4.2' });

        it('offers Install, named after the plugin, its version and source, for a plugin not on the deployment', () => {
            render();
            expectStoreRequest().flush(storePage([buildStoreListing()]));
            fixture.detectChanges();

            expect(actions()).toEqual(['Install']);
            expect(installButton('Weather')!.getAttribute('aria-label')).toBe('Install Weather 1.2.0 from Acme market');
        });

        it.each([
            ['from this source, at the listed version', installed(), 'Installed'],
            ['from this source, at another version', installed({ version: '1.1.0' }), 'Installed 1.1.0'],
            ['from another source', installed({ market_source_id: 9 }), 'Installed from another source'],
            [
                'by upload, or from a removed source',
                installed({ market_source_id: null }),
                'Installed from another source',
            ],
            ['and failing', installed({ state: 'failed' }), 'Installed'],
        ])('says a plugin is installed %s, and offers no Install', (_case, plugin, expected) => {
            render();
            expectStoreRequest().flush(storePage([buildStoreListing({ installed: plugin })]));
            fixture.detectChanges();

            expect(actions()).toEqual([expected]);
            expect(installButton('Weather')).toBeUndefined();
        });

        it('links an uninstalled plugin, whose data is kept, to its page instead of offering Install', () => {
            render();
            expectStoreRequest().flush(
                storePage([buildStoreListing({ installed: installed({ state: 'uninstalling' }) })])
            );
            fixture.detectChanges();

            const link = element.querySelector('.store__action a')!;
            expect(actions()).toEqual(['Uninstalled — data kept']);
            expect(link.getAttribute('href')).toBe('/workspace/plugins/weather');
            expect(link.getAttribute('aria-label')).toBe('Uninstalled — data kept: open the page of Weather');
            expect(installButton('Weather')).toBeUndefined();
        });

        it('asks for the release the row lists, and says it downloads while the request runs', () => {
            const request = startInstall([buildStoreListing(), atlas], 'Weather');

            expect(request.request.method).toBe('POST');
            expect(request.request.body).toEqual({ source_id: 4, plugin_identifier: 'weather', version: '1.2.0' });
            expect(actions()).toEqual(['Downloading…', 'Install']);
            expect(installButton('Weather')!.getAttribute('aria-label')).toBe('Downloading Weather…');
            expect(status()).toBe('Downloading Weather 1.2.0 from Acme market…');

            request.flush(buildPackageReview());
        });

        it('runs one install at a time: every Install waits while one downloads', () => {
            const request = startInstall([buildStoreListing(), atlas], 'Weather');

            expect(installButton('Weather')!.getAttribute('aria-disabled')).toBe('true');
            expect(installButton('Atlas')!.getAttribute('aria-disabled')).toBe('true');
            expect(tooltipOf('Atlas')).toBe('Another plugin is downloading');
            expect(tooltipOf('Weather')).toBe('');
            installButton('Atlas')!.click();
            fixture.detectChanges();
            // afterEach verifies that the click sent no second install request.

            request.flush(buildPackageReview());
        });

        it('opens the review of the downloaded package, the one an upload opens', () => {
            const review = buildPackageReview({ market_source: buildPluginMarketSourceRef() });
            startInstall([buildStoreListing()], 'Weather').flush(review);
            fixture.detectChanges();

            expect(dialogs.opened).toEqual([{ review }]);
            expect(actions()).toEqual(['Install']);
            expect(installButton('Weather')!.hasAttribute('aria-disabled')).toBe(false);
            expect(status()).toBe('');
        });

        it("opens the plugin's page once the review is approved", async () => {
            startInstall([buildStoreListing()], 'Weather').flush(buildPackageReview());

            dialogs.close({ kind: 'approved', plugin: buildPluginDetail() });
            await fixture.whenStable();

            expect(TestBed.inject(Router).url).toBe('/workspace/plugins/weather');
        });

        it('loads the Store again once the review is rejected', () => {
            startInstall([buildStoreListing()], 'Weather').flush(buildPackageReview());

            dialogs.close({ kind: 'rejected' });
            fixture.detectChanges();
            expectStoreRequest().flush(storePage([buildStoreListing({ version: '1.3.0' })]));
            fixture.detectChanges();

            expect(rows()).toEqual(['Weather | 1.3.0 | Acme market']);
            expect(actions()).toEqual(['Install']);
            expect(element.querySelector('.store__notice')).toBeNull();
            expect(TestBed.inject(Router).url).toBe('/');
        });

        it("points to the plugin's page once the review is closed, where the package waits for review", async () => {
            startInstall([buildStoreListing()], 'Weather').flush(buildPackageReview());

            dialogs.close(undefined);
            fixture.detectChanges();
            // A pending package is not an installed plugin, so the Store still offers Install.
            expectStoreRequest().flush(storePage([buildStoreListing()]));
            fixture.detectChanges();

            const notice = element.querySelector('.store__notice')!;
            expect(actions()).toEqual(['Install']);
            expect(text(notice)).toBe(
                'Weather 1.2.0 waits for review. Review it on its page in Plugins, without downloading it again.'
            );
            expect(notice.querySelector('a')!.getAttribute('href')).toBe('/workspace/plugins/weather');
            // The focus goes back to the Install button, so the note is also read out.
            await new Promise((resolve) => setTimeout(resolve, 150));
            expect(text(document.querySelector('.cdk-live-announcer-element'))).toBe(
                'Weather 1.2.0 waits for review on its page in Plugins.'
            );
            expect(TestBed.inject(Router).url).toBe('/');

            installButton('Weather')!.click();
            fixture.detectChanges();
            expect(element.querySelector('.store__notice')).toBeNull();
            expectInstallRequest().flush(buildPackageReview());
        });

        it('says why the install was refused, opens no review, and lets the SuperAdmin try again', () => {
            const message = 'The package is signed by key 0011223344556677, which Acme market does not pin.';
            refused(startInstall([buildStoreListing()], 'Weather'), 502, { code: 'market_package_untrusted', message });

            expect(installError()!.getAttribute('role')).toBe('alert');
            expect(text(installError())).toBe(message);
            expect(dialogs.opened).toEqual([]);
            expect(actions()).toEqual(['Install']);
            expect(installButton('Weather')!.hasAttribute('aria-disabled')).toBe(false);
        });

        it('lists the problems of a refused package, and clears them on the next install', () => {
            refused(startInstall([buildStoreListing()], 'Weather'), 400, {
                code: 'invalid_plugin',
                message: 'Invalid plugin.',
                errors: [{ loc: 'manifest.backend.image', message: 'Unknown base image.' }],
            });

            expect(text(installError()!.querySelector('li'))).toBe('manifest.backend.image: Unknown base image.');

            installButton('Weather')!.click();
            fixture.detectChanges();

            expect(installError()).toBeNull();
            expectInstallRequest().flush(buildPackageReview());
        });

        it("shows the server's sentence as text, never as markup", () => {
            refused(startInstall([buildStoreListing()], 'Weather'), 409, {
                code: 'plugin_identifier_taken',
                message: 'weather is already installed from <b>Beacon</b>.',
            });
            expectStoreRequest().flush(storePage([buildStoreListing()]));
            fixture.detectChanges();

            expect(text(installError())).toBe('weather is already installed from <b>Beacon</b>.');
            expect(installError()!.querySelector('b')).toBeNull();
        });

        it.each([
            ['market_listing_not_found', 404],
            ['market_listing_changed', 409],
            ['market_source_not_found', 404],
            ['market_release_revoked', 409],
            ['market_index_expired', 409],
        ])('loads the Store again after %s, keeping the reason shown', (code, statusCode) => {
            refused(startInstall([buildStoreListing()], 'Weather'), statusCode, { code, message: 'Server text.' });

            expectStoreRequest().flush(storePage([buildStoreListing({ version: '1.3.0' })]));
            fixture.detectChanges();

            expect(rows()).toEqual(['Weather | 1.3.0 | Acme market']);
            expect(installError()).not.toBeNull();
        });

        it('names the plugin when the failure says nothing the Store knows', () => {
            refused(startInstall([buildStoreListing()], 'Weather'), 502, {});

            expect(text(installError())).toBe("Couldn't install Weather.");
        });
    });
});
