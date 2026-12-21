import { OverlayContainer } from '@angular/cdk/overlay';
import { Location } from '@angular/common';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter, Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Subject } from 'rxjs';

import { activeOrgInterceptor } from '../../../../core/interceptors/active-org.interceptor';
import { ApiGetRequest } from '../../../../core/models/api-request.model';
import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import {
    PluginReviewDialogData,
    PluginReviewDialogResult,
} from '../../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginStoreListing } from '../../models/plugin-store.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { buildErrorBody, buildProblemListErrorBody } from '../../testing/plugin-error-fixtures';
import { buildPackageReview, buildPluginDetail, buildPluginMarketSourceRef } from '../../testing/plugin-fixtures';
import { buildStoreFacets, buildStoreInstalled, buildStoreListing } from '../../testing/plugin-store-fixtures';
import { PLUGIN_STORE_SEARCH_DEBOUNCE_MS, PluginStorePageComponent } from './plugin-store-page.component';

/** Stands in for the pages the Store links to, so a navigation to them has somewhere to land. */
@Component({ template: '' })
class StubPageComponent {}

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

const STORE_URL = '/api/plugin-store/';
const FACETS_URL = '/api/plugin-store/facets/';
const INSTALL_URL = '/api/admin/plugin-store/install/';
/** Long enough for the search to stop waiting for more keystrokes. */
const AFTER_DEBOUNCE_MS = PLUGIN_STORE_SEARCH_DEBOUNCE_MS + 50;

function storePage(listings: PluginStoreListing[], count = listings.length): ApiGetRequest<PluginStoreListing> {
    return { count, next: null, previous: null, results: listings };
}

function wait(milliseconds: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

describe('PluginStorePageComponent', () => {
    let harness: RouterTestingHarness;
    let http: HttpTestingController;
    let dialogs: FakePluginDialogs;
    let isSuperadmin: boolean;

    function element(): HTMLElement {
        return harness.routeNativeElement!;
    }

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function detectChanges(): void {
        harness.fixture.detectChanges();
    }

    function expectStoreRequest(): TestRequest {
        return http.expectOne((candidate) => candidate.url === STORE_URL);
    }

    /** The list request's query, as `name=value` pairs. */
    function queryOf(request: TestRequest): string {
        return request.request.params.toString();
    }

    /** Opens the Store at `url` and answers the facets; the list request is left to the test. */
    async function open(url = '/plugin-store'): Promise<void> {
        harness = await RouterTestingHarness.create(url);
        detectChanges();
        http.expectOne(FACETS_URL).flush(buildStoreFacets());
        detectChanges();
    }

    /** Opens the Store and answers its first list request with the listings given. */
    async function render(listings: PluginStoreListing[], count = listings.length): Promise<void> {
        await open();
        expectStoreRequest().flush(storePage(listings, count));
        detectChanges();
    }

    function respond(request: TestRequest, listings: PluginStoreListing[], count = listings.length): void {
        request.flush(storePage(listings, count));
        detectChanges();
    }

    /** Each card as "name | publisher · source · version | summary". */
    function cards(): string[] {
        return Array.from(element().querySelectorAll('.store-card')).map((card) =>
            [
                text(card.querySelector('.store-card__name')),
                text(card.querySelector('.store-card__meta')),
                text(card.querySelector('.store-card__summary')),
            ].join(' | ')
        );
    }

    function badges(): string[][] {
        return Array.from(element().querySelectorAll('.store-card')).map((card) =>
            Array.from(card.querySelectorAll('app-status-badge')).map((badge) => text(badge))
        );
    }

    function actions(): string[] {
        return Array.from(element().querySelectorAll('.store-card')).map((card) =>
            text(card.querySelector('app-plugin-store-install-action'))
        );
    }

    function installButton(name: string): HTMLButtonElement | undefined {
        return Array.from(element().querySelectorAll<HTMLButtonElement>('.store-card__action button')).find((button) =>
            button.getAttribute('aria-label')?.includes(name)
        );
    }

    /** The tooltip the named Install button shows on hover and focus; empty for none. */
    function tooltipOf(name: string): string {
        const button = harness.fixture.debugElement
            .queryAll(By.css('.store-card__action button'))
            .find((candidate) => candidate.attributes['aria-label']?.includes(name))!;
        return button.injector.get(MatTooltip).message;
    }

    function status(): string {
        return text(element().querySelector('[role="status"]'));
    }

    function installError(): HTMLElement | null {
        return element().querySelector('.install-feedback__error');
    }

    function expectInstallRequest(): TestRequest {
        return http.expectOne((candidate) => candidate.url === INSTALL_URL);
    }

    function type(value: string): void {
        const input = element().querySelector<HTMLInputElement>('app-search input')!;
        input.value = value;
        input.dispatchEvent(new Event('input'));
        detectChanges();
    }

    function toggle(label: string): void {
        const toggleLabel = Array.from(element().querySelectorAll<HTMLLabelElement>('.store__toggle')).find(
            (candidate) => text(candidate) === label
        )!;
        toggleLabel.querySelector<HTMLInputElement>('input')!.click();
        detectChanges();
    }

    /** Opens the select that shows `current` and picks `option` in its panel. */
    function choose(current: string, option: string): void {
        const trigger = Array.from(element().querySelectorAll<HTMLButtonElement>('app-select button')).find(
            (button) => text(button) === current
        )!;
        trigger.click();
        detectChanges();
        const panel = TestBed.inject(OverlayContainer).getContainerElement();
        Array.from(panel.querySelectorAll<HTMLButtonElement>('.selector__option'))
            .find((candidate) => text(candidate.querySelector('.selector__text')) === option)!
            .click();
        detectChanges();
    }

    /** Renders the Store with the listings given, then clicks Install on the named one. */
    async function startInstall(listings: PluginStoreListing[], name: string): Promise<TestRequest> {
        await render(listings);
        installButton(name)!.click();
        detectChanges();
        return expectInstallRequest();
    }

    function refused(request: TestRequest, statusCode: number, body: object): void {
        request.flush(body, { status: statusCode, statusText: 'Refused' });
        detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogs = new FakePluginDialogs();
        isSuperadmin = true;
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    { path: 'plugin-store', component: PluginStorePageComponent },
                    { path: 'plugin-store/:sourceId/:identifier', component: StubPageComponent },
                    { path: 'workspace/plugins/:identifier', component: StubPageComponent },
                    { path: 'workspace/plugin-market/sources', component: StubPageComponent },
                ]),
                // The app's own interceptor, so the tests see which organization a request names, if any.
                provideHttpClient(withInterceptors([activeOrgInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: PluginDialogsService, useValue: dialogs },
                {
                    provide: PermissionsService,
                    useValue: {
                        get isSuperadmin(): boolean {
                            return isSuperadmin;
                        },
                    },
                },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        TestBed.inject(ActiveOrgService).set(1);
    });

    // No test may leave a request unanswered or send one it did not expect.
    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
        try {
            http.verify();
        } finally {
            // A failed verify must not leave the module standing for the next test.
            TestBed.resetTestingModule();
        }
    });

    describe('browsing', () => {
        it('shows each plugin as a card, once per source that lists it, asking for the first page unfiltered', async () => {
            await open();
            const request = expectStoreRequest();
            respond(request, [
                buildStoreListing(),
                buildStoreListing({ source: { id: 5, name: 'Beacon market' }, version: '1.3.0' }),
                buildStoreListing({
                    plugin_identifier: 'atlas',
                    name: 'Atlas',
                    summary: '',
                    publisher_name: 'Atlas Co',
                }),
            ]);

            expect(request.request.method).toBe('GET');
            expect(request.request.headers.get('X-Organization-Id')).toBe('1');
            expect(queryOf(request)).toBe('page=1&page_size=24');
            expect(cards()).toEqual([
                'Weather | Acme Labs · Acme market · 1.2.0 | Forecasts for the places your organization cares about.',
                'Weather | Acme Labs · Beacon market · 1.3.0 | Forecasts for the places your organization cares about.',
                'Atlas | Atlas Co · Acme market · 1.2.0 | ',
            ]);
            expect(text(element().querySelector('.store__count'))).toBe('3 plugins');
        });

        it('shows the newest version a source offers, badged Beta when it is a beta one', async () => {
            await render([
                buildStoreListing({ offered_version: '1.3.0-beta.1', offered_channel: 'beta' }),
                buildStoreListing({ source: { id: 5, name: 'Beacon market' } }),
            ]);

            expect(cards()).toEqual([
                'Weather | Acme Labs · Acme market · 1.3.0-beta.1 | Forecasts for the places your organization cares about.',
                'Weather | Acme Labs · Beacon market · 1.2.0 | Forecasts for the places your organization cares about.',
            ]);
            expect(badges()).toEqual([['Beta'], []]);
        });

        it("opens the plugin's page from its card", async () => {
            await render([buildStoreListing({ source: { id: 5, name: 'Beacon market' } })]);

            const link = element().querySelector<HTMLAnchorElement>('.store-card__link')!;
            expect(link.getAttribute('href')).toBe('/plugin-store/5/weather');

            link.click();
            await harness.fixture.whenStable();
            expect(TestBed.inject(Router).url).toBe('/plugin-store/5/weather');
        });

        it.each([
            ['not on the deployment, not in the organization', {}, []],
            ['installed from this source', { installed: buildStoreInstalled() }, ['Installed']],
            [
                'installed from this source at another version',
                { installed: buildStoreInstalled({ version: '1.1.0' }) },
                ['Installed 1.1.0'],
            ],
            [
                'installed from another source, naming it',
                { installed: buildStoreInstalled({ market_source_id: 9, market_source_name: 'Beacon market' }) },
                ['Installed from Beacon market'],
            ],
            ['uninstalled, its data kept', { installed: buildStoreInstalled({ state: 'uninstalling' }) }, []],
            [
                'installed from an upload or a removed source',
                { installed: buildStoreInstalled({ market_source_id: null, market_source_name: null }) },
                ['Installed from another source'],
            ],
            [
                'available to the organization',
                { installed: buildStoreInstalled(), organization_status: 'available' as const },
                ['Installed', 'Available'],
            ],
            [
                'added to the organization',
                { installed: buildStoreInstalled(), organization_status: 'added' as const },
                ['Installed', 'Added'],
            ],
            [
                'with an update pending in the organization',
                { installed: buildStoreInstalled(), organization_status: 'update_pending' as const },
                ['Installed', 'Update pending'],
            ],
            [
                'revoked by its market in the organization',
                { installed: buildStoreInstalled(), organization_status: 'revoked' as const },
                ['Installed', 'Revoked by market'],
            ],
            [
                'suspended in the organization',
                { installed: buildStoreInstalled(), organization_status: 'suspended' as const },
                ['Installed', 'Suspended'],
            ],
        ])('badges a plugin %s', async (_case, overrides, expected) => {
            await render([buildStoreListing(overrides)]);

            expect(badges()).toEqual([expected]);
        });

        it.each([
            ["EpicStaff's own address", '/api/plugin-store/media/aa11/', true],
            ['a market address', 'https://market.acme.example/icon.png', false],
            ['no stored icon', null, false],
        ])('shows the icon from %s: %s', async (_case, iconUrl, shown) => {
            await render([buildStoreListing({ icon_url: iconUrl })]);

            const card = element().querySelector('.store-card')!;
            expect(card.querySelector('img')?.getAttribute('src') ?? null).toBe(shown ? iconUrl : null);
            expect(card.querySelector('.plugin-icon--placeholder') !== null).toBe(!shown);
        });

        it('says the Store could not load, and loads it again on Retry', async () => {
            await open();
            expectStoreRequest().flush('Bad gateway', { status: 502, statusText: 'Bad Gateway' });
            detectChanges();

            expect(text(element().querySelector('[role="alert"] span'))).toBe("Couldn't load the Plugin store.");
            expect(element().querySelector('.store__empty')).toBeNull();

            element().querySelector<HTMLButtonElement>('[role="alert"] button')!.click();
            detectChanges();
            respond(expectStoreRequest(), [buildStoreListing()]);

            expect(element().querySelector('[role="alert"]')).toBeNull();
            expect(cards().length).toBe(1);
        });

        describe('outside any organization (a SuperAdmin without one)', () => {
            beforeEach(() => TestBed.inject(ActiveOrgService).set(null));

            it('browses without naming an organization, and badges no plugin as in one', async () => {
                await open();
                const request = expectStoreRequest();
                respond(request, [buildStoreListing({ installed: buildStoreInstalled(), organization_status: null })]);

                expect(request.request.headers.has('X-Organization-Id')).toBe(false);
                expect(cards().length).toBe(1);
                expect(badges()).toEqual([['Installed']]);
            });

            it('offers no In my organization filter, and never sends one an address carries', async () => {
                await open('/plugin-store?in_my_org=true&installed=true');
                const request = expectStoreRequest();
                respond(request, [buildStoreListing({ organization_status: null })]);

                expect(queryOf(request)).toBe('page=1&page_size=24&installed=true');
                expect(Array.from(element().querySelectorAll('.store__toggle')).map((label) => text(label))).toEqual([
                    'Installed',
                ]);
            });
        });

        it('still shows it loads while a newer filter change replaces a slow request', async () => {
            await render([buildStoreListing()]);

            toggle('Installed');
            const replaced = expectStoreRequest();
            toggle('In my organization');

            expect(replaced.cancelled).toBe(true);
            expect(element().querySelector('.store__grid')!.getAttribute('aria-busy')).toBe('true');
            expect(element().querySelector('.store__empty')).toBeNull();

            respond(expectStoreRequest(), [buildStoreListing()]);
            expect(element().querySelector('.store__grid')!.getAttribute('aria-busy')).toBe('false');
        });

        it('loads again for the organization switched to: whether a plugin is in it depends on it', async () => {
            await render([buildStoreListing({ organization_status: 'added' })]);
            expect(badges()).toEqual([['Added']]);

            TestBed.inject(ActiveOrgService).set(2);
            detectChanges();
            respond(expectStoreRequest(), [buildStoreListing()]);

            expect(badges()).toEqual([[]]);
        });

        it.each([
            [24, false],
            [25, true],
        ])('with %i plugins in all, shows pagination: %s', async (count, shown) => {
            await render([buildStoreListing()], count);

            expect(element().querySelector('app-pagination-controls') !== null).toBe(shown);
        });

        it('asks for the page chosen, and keeps it in the address', async () => {
            await render([buildStoreListing()], 60);

            element().querySelector<HTMLButtonElement>('button[aria-label="Page 2"]')!.click();
            detectChanges();
            const second = expectStoreRequest();
            respond(second, [buildStoreListing({ plugin_identifier: 'atlas', name: 'Atlas' })], 60);
            await harness.fixture.whenStable();

            expect(second.request.params.get('page')).toBe('2');
            expect(TestBed.inject(Router).url).toBe('/plugin-store?page=2');
        });
    });

    describe('searching and filtering', () => {
        it('searches once typing pauses, trimmed, from the first page, and keeps the search in the address', async () => {
            await open('/plugin-store?page=3');
            expect(expectStoreRequest().request.params.get('page')).toBe('3');

            type('ra');
            type('  rain  ');
            await wait(AFTER_DEBOUNCE_MS);
            detectChanges();
            const searched = expectStoreRequest();
            respond(searched, [buildStoreListing()]);
            await harness.fixture.whenStable();

            expect(queryOf(searched)).toBe('page=1&page_size=24&q=rain');
            expect(TestBed.inject(Router).url).toBe('/plugin-store?q=rain');
        });

        it.each([
            ['the source', () => choose('All sources', 'Beacon market'), 'source=5'],
            ['the category', () => choose('All categories', 'weather'), 'category=weather'],
            ['Installed', () => toggle('Installed'), 'installed=true'],
            ['In my organization', () => toggle('In my organization'), 'in_my_org=true'],
        ])('filters by %s, from the first page', async (_case, act, expectedParameter) => {
            await open('/plugin-store?page=2');
            respond(expectStoreRequest(), [buildStoreListing()], 60);

            act();
            const filtered = expectStoreRequest();
            respond(filtered, []);

            expect(queryOf(filtered)).toBe(`page=1&page_size=24&${expectedParameter}`);
        });

        it('offers the sources and categories the Store lists, with how many plugins each has', async () => {
            await render([buildStoreListing()]);

            const sourceTrigger = Array.from(element().querySelectorAll<HTMLButtonElement>('app-select button')).find(
                (button) => text(button) === 'All sources'
            )!;
            sourceTrigger.click();
            detectChanges();
            const options = Array.from(
                TestBed.inject(OverlayContainer).getContainerElement().querySelectorAll('.selector__option')
            ).map((option) =>
                [text(option.querySelector('.selector__text')), text(option.querySelector('.selector__tip'))].join(' ')
            );

            expect(options).toEqual(['All sources ', 'Acme market 12', 'Beacon market 3']);
        });

        it('starts from the search, filters and page in the address, as Back from a plugin page finds them', async () => {
            await open('/plugin-store?q=rain&source=5&category=weather&installed=true&in_my_org=true&page=2');
            const request = expectStoreRequest();
            respond(request, [buildStoreListing()], 60);

            expect(queryOf(request)).toBe(
                'page=2&page_size=24&q=rain&source=5&category=weather&installed=true&in_my_org=true'
            );
            expect(element().querySelector<HTMLInputElement>('app-search input')!.value).toBe('rain');
            expect(
                Array.from(element().querySelectorAll<HTMLInputElement>('.store__toggle input')).map(
                    (box) => box.checked
                )
            ).toEqual([true, true]);
        });

        it('says no plugin matches, and Clear filters shows them all again', async () => {
            await open('/plugin-store?installed=true');
            respond(expectStoreRequest(), []);

            expect(text(element().querySelector('.store__empty-title'))).toBe('No plugins match');

            Array.from(element().querySelectorAll<HTMLButtonElement>('.store__empty button'))
                .find((button) => text(button) === 'Clear filters')!
                .click();
            detectChanges();
            const cleared = expectStoreRequest();
            respond(cleared, [buildStoreListing()]);

            expect(queryOf(cleared)).toBe('page=1&page_size=24');
            expect(cards().length).toBe(1);
        });

        it('clears the search at once with Clear filters: one request, none after the typing pause', async () => {
            await open('/plugin-store?q=rain&installed=true');
            respond(expectStoreRequest(), []);

            Array.from(element().querySelectorAll<HTMLButtonElement>('.store__empty button'))
                .find((button) => text(button) === 'Clear filters')!
                .click();
            detectChanges();
            const cleared = expectStoreRequest();
            respond(cleared, [buildStoreListing()]);
            await wait(AFTER_DEBOUNCE_MS);
            detectChanges();

            expect(queryOf(cleared)).toBe('page=1&page_size=24');
            expect(element().querySelector<HTMLInputElement>('app-search input')!.value).toBe('');
            // afterEach verifies that the pause sent no second request.
        });

        it('keeps the page an address asks for when its search has spaces around it', async () => {
            await open('/plugin-store?q=%20weather%20&page=3');
            const first = expectStoreRequest();
            respond(first, [buildStoreListing()], 80);
            await wait(AFTER_DEBOUNCE_MS);
            detectChanges();
            await harness.fixture.whenStable();

            expect(queryOf(first)).toBe('page=3&page_size=24&q=weather');
            expect(TestBed.inject(Router).url).toBe('/plugin-store?q=weather&page=3');
            // afterEach verifies that the search settling sent no second request back to page 1.
        });

        it('follows the address: a link to the bare Store (Browse plugins) clears the search it shows', async () => {
            await open('/plugin-store?q=weather');
            respond(expectStoreRequest(), [buildStoreListing()]);

            await TestBed.inject(Router).navigateByUrl('/plugin-store');
            detectChanges();
            const all = expectStoreRequest();
            respond(all, [buildStoreListing(), buildStoreListing({ plugin_identifier: 'atlas', name: 'Atlas' })]);

            // The search field's ngModel writes its value once the page settles.
            await harness.fixture.whenStable();

            expect(queryOf(all)).toBe('page=1&page_size=24');
            expect(element().querySelector<HTMLInputElement>('app-search input')!.value).toBe('');
            expect(TestBed.inject(Router).url).toBe('/plugin-store');
        });

        it('follows the address to the filters and page it names, keeping its page', async () => {
            await render([buildStoreListing()]);

            await TestBed.inject(Router).navigateByUrl('/plugin-store?installed=true&page=2');
            detectChanges();
            const followed = expectStoreRequest();
            respond(followed, [buildStoreListing()], 60);

            expect(queryOf(followed)).toBe('page=2&page_size=24&installed=true');
            expect(element().querySelector<HTMLInputElement>('.store__toggle input')!.checked).toBe(true);
        });

        it.each([
            [[buildStoreListing()], '1 plugin found'],
            [[], 'No plugins match'],
        ])('announces what a filter change found', async (listings, announcement) => {
            await render([buildStoreListing(), buildStoreListing({ plugin_identifier: 'atlas', name: 'Atlas' })]);

            toggle('Installed');
            respond(expectStoreRequest(), listings);
            await wait(150);

            expect(text(document.querySelector('.cdk-live-announcer-element'))).toBe(announcement);
        });

        it('hands a plugin page the search, filters and page shown, for its way back', async () => {
            await open('/plugin-store?q=rain&installed=true&page=2');
            respond(expectStoreRequest(), [buildStoreListing()], 60);

            element().querySelector<HTMLAnchorElement>('.store-card__link')!.click();
            await harness.fixture.whenStable();

            expect(TestBed.inject(Router).url).toBe('/plugin-store/4/weather');
            expect(TestBed.inject(Location).getState()).toEqual(
                expect.objectContaining({ pluginStoreQuery: { q: 'rain', installed: 'true', page: '2' } })
            );
        });

        it.each([
            [true, 'Add a market source to see its plugins here once it syncs.', '/workspace/plugin-market/sources'],
            [false, 'Plugins show here once a SuperAdmin adds a market source.', null],
        ])(
            'with no plugin in any source (SuperAdmin: %s), says how plugins get there',
            async (superadmin, subtitle, link) => {
                isSuperadmin = superadmin;
                await render([]);

                expect(text(element().querySelector('.store__empty-title'))).toBe('No plugins in the Plugin store yet');
                expect(text(element().querySelector('.store__empty-subtitle'))).toBe(subtitle);
                expect(element().querySelector('.store__empty a')?.getAttribute('href') ?? null).toBe(link);
            }
        );
    });

    describe('installing', () => {
        const atlas = buildStoreListing({ plugin_identifier: 'atlas', name: 'Atlas', version: '0.4.2' });

        it('shows no blocked line to anyone but a SuperAdmin', async () => {
            isSuperadmin = false;
            await render([
                buildStoreListing({
                    install_blocker: { code: 'installed_from_upload', source: null, source_url: null },
                }),
            ]);

            expect(element().querySelector('.store-card__blocked')).toBeNull();
        });

        it('offers Install to a SuperAdmin only', async () => {
            isSuperadmin = false;
            await render([buildStoreListing()]);

            expect(element().querySelector('app-plugin-store-install-action')).toBeNull();
            expect(installButton('Weather')).toBeUndefined();
        });

        it('offers Install, named after the plugin, its version and source, for a plugin not on the deployment', async () => {
            await render([
                buildStoreListing(),
                buildStoreListing({ installed: buildStoreInstalled({ version: '1.0.0' }) }),
            ]);

            expect(actions()).toEqual(['Install', '']);
            expect(installButton('Weather')!.getAttribute('aria-label')).toBe('Install Weather 1.2.0 from Acme market');
        });

        it('links an uninstalled plugin, whose data is kept, to its page instead of offering Install', async () => {
            await render([buildStoreListing({ installed: buildStoreInstalled({ state: 'uninstalling' }) })]);

            const link = element().querySelector('.store-card__action a')!;
            expect(actions()).toEqual(['Uninstalled — data kept']);
            expect(link.getAttribute('href')).toBe('/workspace/plugins/weather');
            expect(link.getAttribute('aria-label')).toBe('Uninstalled — data kept: open the page of Weather');
            expect(installButton('Weather')).toBeUndefined();
        });

        it('asks for the release the card lists, and says it downloads while the request runs', async () => {
            const request = await startInstall([buildStoreListing(), atlas], 'Weather');

            expect(request.request.method).toBe('POST');
            expect(request.request.body).toEqual({ source_id: 4, plugin_identifier: 'weather', version: '1.2.0' });
            expect(actions()).toEqual(['Downloading…', 'Install']);
            expect(installButton('Weather')!.getAttribute('aria-label')).toBe('Downloading Weather…');
            expect(status()).toBe('Downloading Weather 1.2.0 from Acme market…');

            request.flush(buildPackageReview());
        });

        describe('a beta version', () => {
            const betaWeather = buildStoreListing({ offered_version: '1.3.0-beta.1', offered_channel: 'beta' });

            it('says it is a beta version next to its Install, which it describes', async () => {
                await render([betaWeather, atlas]);

                const [betaAction, stableAction] = Array.from(
                    element().querySelectorAll('app-plugin-store-install-action')
                );
                const notice = betaAction.querySelector('.install-action__beta')!;
                expect(text(notice)).toBe('This is a beta version');
                expect(installButton('Weather')!.getAttribute('aria-describedby')!.split(' ')).toContain(notice.id);
                expect(stableAction.querySelector('.install-action__beta')).toBeNull();
            });

            it('downloads the beta version the card shows', async () => {
                const request = await startInstall([betaWeather], 'Weather');

                expect(request.request.body).toEqual({
                    source_id: 4,
                    plugin_identifier: 'weather',
                    version: '1.3.0-beta.1',
                });
                request.flush(buildPackageReview({ version: '1.3.0-beta.1', market_channel: 'beta' }));
            });

            it('shows a plugin with beta versions only at its beta version, badged, and installs that version', async () => {
                const betaOnly = buildStoreListing({
                    version: null,
                    offered_version: '0.1.0-beta.3',
                    offered_channel: 'beta',
                });
                await render([betaOnly]);

                expect(cards()).toEqual([
                    'Weather | Acme Labs · Acme market · 0.1.0-beta.3 | Forecasts for the places your organization ' +
                        'cares about.',
                ]);
                expect(badges()).toEqual([['Beta']]);
                installButton('Weather')!.click();
                detectChanges();
                const request = expectInstallRequest();

                expect(request.request.body).toEqual({
                    source_id: 4,
                    plugin_identifier: 'weather',
                    version: '0.1.0-beta.3',
                });
                request.flush(buildPackageReview({ version: '0.1.0-beta.3', market_channel: 'beta' }));
            });
        });

        it('runs one install at a time: every Install waits while one downloads', async () => {
            const request = await startInstall([buildStoreListing(), atlas], 'Weather');

            expect(installButton('Weather')!.getAttribute('aria-disabled')).toBe('true');
            expect(installButton('Atlas')!.getAttribute('aria-disabled')).toBe('true');
            expect(tooltipOf('Atlas')).toBe('Another plugin is downloading');
            expect(tooltipOf('Weather')).toBe('');
            installButton('Atlas')!.click();
            detectChanges();
            // afterEach verifies that the click sent no second install request.

            request.flush(buildPackageReview());
        });

        it.each([
            [
                'installed from another source',
                buildStoreListing({
                    installed: buildStoreInstalled({ market_source_id: 9, market_source_name: 'Beacon market' }),
                    install_blocker: {
                        code: 'installed_from_other_source',
                        source: { id: 9, name: 'Beacon market' },
                        source_url: null,
                    },
                }),
                'Installed from Beacon market. A plugin id can be installed from one source only, and updates come ' +
                    'only from that source. To switch, delete it permanently on its page in Plugins first.',
                "Can't install: installed from Beacon market",
            ],
            [
                'waiting for review from another source',
                buildStoreListing({
                    install_blocker: {
                        code: 'review_pending_from_other_source',
                        source: { id: 9, name: 'Beacon market' },
                        source_url: null,
                    },
                }),
                'A package from Beacon market is waiting for review. A plugin id can be installed from one source ' +
                    "only, and updates come only from that source. Approve or reject it on the plugin's page in " +
                    'Plugins first.',
                "Can't install: a package from Beacon market awaits review",
            ],
        ])(
            'makes Install wait on a listing whose plugin id is %s, saying why',
            async (_case, listing, reason, line) => {
                await render([listing, atlas]);

                expect(actions()).toEqual(['Install', 'Install']);
                expect(installButton('Weather')!.getAttribute('aria-disabled')).toBe('true');
                // The whole reason in the tooltip, and a short line visible on the card that the button points to.
                expect(tooltipOf('Weather')).toBe(reason);
                const blocked = element().querySelectorAll<HTMLElement>('.store-card__blocked');
                expect(Array.from(blocked).map((paragraph) => text(paragraph))).toEqual([line]);
                expect(installButton('Weather')!.getAttribute('aria-describedby')!.split(' ')).toContain(blocked[0].id);
                expect(installButton('Atlas')!.getAttribute('aria-describedby')).toBeNull();
                expect(installButton('Atlas')!.getAttribute('aria-disabled')).toBeNull();
                installButton('Weather')!.click();
                detectChanges();
                // afterEach verifies that the click sent no install request.
            }
        );

        it("makes Install wait on a row whose source's listing expired, saying why, and leaves the others", async () => {
            await render([buildStoreListing({ index_expired: true }), atlas]);

            expect(installButton('Weather')!.getAttribute('aria-disabled')).toBe('true');
            expect(tooltipOf('Weather')).toBe("The market's listing expired; sync the source first");
            expect(installButton('Atlas')!.getAttribute('aria-disabled')).toBeNull();
            installButton('Weather')!.click();
            detectChanges();
            // afterEach verifies that the click sent no install request.
        });

        it('opens the review of the downloaded package, the one an upload opens', async () => {
            const review = buildPackageReview({ market_source: buildPluginMarketSourceRef() });
            (await startInstall([buildStoreListing()], 'Weather')).flush(review);
            detectChanges();

            expect(dialogs.opened).toEqual([{ review }]);
            expect(actions()).toEqual(['Install']);
            expect(installButton('Weather')!.hasAttribute('aria-disabled')).toBe(false);
            expect(status()).toBe('');
        });

        it("opens the plugin's page in Plugins once the review is approved", async () => {
            (await startInstall([buildStoreListing()], 'Weather')).flush(buildPackageReview());

            dialogs.close({ kind: 'approved', plugin: buildPluginDetail() });
            await harness.fixture.whenStable();

            expect(TestBed.inject(Router).url).toBe('/workspace/plugins/weather');
        });

        it('loads the Store again once the review is rejected', async () => {
            (await startInstall([buildStoreListing()], 'Weather')).flush(buildPackageReview());

            dialogs.close({ kind: 'rejected' });
            detectChanges();
            respond(expectStoreRequest(), [buildStoreListing({ version: '1.3.0' })]);

            expect(cards()[0]).toContain('1.3.0');
            expect(element().querySelector('.install-feedback__notice')).toBeNull();
        });

        it("points to the plugin's page once the review is closed, where the package waits for review", async () => {
            (await startInstall([buildStoreListing()], 'Weather')).flush(buildPackageReview());

            dialogs.close(undefined);
            detectChanges();
            // A pending package is not an installed plugin, so the Store still offers Install.
            respond(expectStoreRequest(), [buildStoreListing()]);

            const notice = element().querySelector('.install-feedback__notice')!;
            expect(actions()).toEqual(['Install']);
            expect(text(notice)).toBe(
                'Weather 1.2.0 waits for review. Review it on its page in Plugins, without downloading it again.'
            );
            expect(notice.querySelector('a')!.getAttribute('href')).toBe('/workspace/plugins/weather');
            // The focus goes back to the Install button, so the note is also read out.
            await wait(150);
            expect(text(document.querySelector('.cdk-live-announcer-element'))).toBe(
                'Weather 1.2.0 waits for review on its page in Plugins.'
            );

            installButton('Weather')!.click();
            detectChanges();
            expect(element().querySelector('.install-feedback__notice')).toBeNull();
            expectInstallRequest().flush(buildPackageReview());
        });

        it('says why the install was refused, opens no review, and lets the SuperAdmin try again', async () => {
            const message = 'The package is signed by key 0011223344556677, which Acme market does not pin.';
            refused(
                await startInstall([buildStoreListing()], 'Weather'),
                502,
                buildErrorBody('market_package_untrusted', message, { type: 'server_error' })
            );

            expect(installError()!.getAttribute('role')).toBe('alert');
            expect(text(installError())).toBe(message);
            expect(dialogs.opened).toEqual([]);
            expect(actions()).toEqual(['Install']);
            expect(installButton('Weather')!.hasAttribute('aria-disabled')).toBe(false);
        });

        it('lists the problems of a refused package, and clears them on the next install', async () => {
            refused(
                await startInstall([buildStoreListing()], 'Weather'),
                400,
                buildProblemListErrorBody('invalid_plugin', [['manifest.backend.image', 'Unknown base image.']])
            );

            expect(text(installError()!.querySelector('li'))).toBe('manifest.backend.image: Unknown base image.');

            installButton('Weather')!.click();
            detectChanges();

            expect(installError()).toBeNull();
            expectInstallRequest().flush(buildPackageReview());
        });

        it("shows the server's sentence as text, never as markup", async () => {
            refused(
                await startInstall([buildStoreListing()], 'Weather'),
                409,
                buildErrorBody('plugin_identifier_taken', 'weather is already installed from <b>Beacon</b>.')
            );
            respond(expectStoreRequest(), [buildStoreListing()]);

            expect(text(installError())).toBe('weather is already installed from <b>Beacon</b>.');
            expect(installError()!.querySelector('b')).toBeNull();
        });

        it.each([
            ['market_listing_not_found', 404],
            ['market_listing_changed', 409],
            ['market_source_not_found', 404],
            ['market_release_revoked', 409],
            ['market_index_expired', 409],
        ])('loads the Store again after %s, keeping the reason shown', async (code, statusCode) => {
            refused(
                await startInstall([buildStoreListing()], 'Weather'),
                statusCode,
                buildErrorBody(code, 'Server text.')
            );

            respond(expectStoreRequest(), [buildStoreListing({ version: '1.3.0' })]);

            expect(cards()[0]).toContain('1.3.0');
            expect(installError()).not.toBeNull();
        });

        it('names the plugin when the failure says nothing the Store knows', async () => {
            refused(await startInstall([buildStoreListing()], 'Weather'), 502, {});

            expect(text(installError())).toBe("Couldn't install Weather.");
        });
    });
});
