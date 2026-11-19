import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import {
    PluginReviewDialogData,
    PluginReviewDialogResult,
} from '../../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginStorePlugin } from '../../models/plugin-store.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { buildPackageReview } from '../../testing/plugin-fixtures';
import {
    buildStoreInstalled,
    buildStorePlugin,
    buildStoreRelease,
    buildStoreVersion,
} from '../../testing/plugin-store-fixtures';
import { PluginStorePluginPageComponent } from './plugin-store-plugin-page.component';

@Component({ template: '' })
class StubPageComponent {}

/** The review dialog: records what it was opened with, and stays open. */
class FakePluginDialogs {
    readonly opened: PluginReviewDialogData[] = [];

    openReview(data: PluginReviewDialogData): Subject<PluginReviewDialogResult | undefined> {
        this.opened.push(data);
        return new Subject<PluginReviewDialogResult | undefined>();
    }
}

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const PLUGIN_URL = '/api/plugin-store/4/weather/';
const INSTALL_URL = '/api/admin/plugin-store/install/';
const LINK_REL = 'noopener noreferrer nofollow ugc';

describe('PluginStorePluginPageComponent', () => {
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

    async function open(url = '/plugin-store/4/weather'): Promise<void> {
        harness = await RouterTestingHarness.create(url);
        detectChanges();
    }

    /** Opens Weather's page and answers it with the plugin given. */
    async function render(plugin: PluginStorePlugin = buildStorePlugin()): Promise<void> {
        await open();
        http.expectOne(PLUGIN_URL).flush(plugin);
        detectChanges();
    }

    /** The section under the heading named `title`. */
    function section(title: string): HTMLElement | null {
        const heading = Array.from(element().querySelectorAll('h2')).find((candidate) => text(candidate) === title);
        return heading?.closest<HTMLElement>('section') ?? null;
    }

    /** Each row of the table under the subheading named `title`, its cells joined by " | ". */
    function tableRows(title: string): string[] {
        const heading = Array.from(element().querySelectorAll('h3')).find((candidate) => text(candidate) === title)!;
        const table = heading.nextElementSibling!;
        return Array.from(table.querySelectorAll('tbody tr')).map((row) =>
            Array.from(row.querySelectorAll('td'))
                .map((cell) => text(cell))
                .join(' | ')
        );
    }

    /** Each term of a facts list with its description: "term: description". */
    function facts(title: string): string[] {
        const terms = Array.from(section(title)!.querySelectorAll('dt'));
        return terms.map((term) => `${text(term)}: ${text(term.nextElementSibling)}`);
    }

    function links(title: string): [string, string | null, string | null, string | null][] {
        return Array.from(section(title)!.querySelectorAll<HTMLAnchorElement>('a')).map((link) => [
            text(link),
            link.getAttribute('href'),
            link.getAttribute('target'),
            link.getAttribute('rel'),
        ]);
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogs = new FakePluginDialogs();
        isSuperadmin = false;
        TestBed.configureTestingModule({
            providers: [
                provideRouter(
                    [
                        { path: 'plugin-store/:sourceId/:identifier', component: PluginStorePluginPageComponent },
                        { path: 'plugin-store', component: StubPageComponent },
                        { path: 'workspace/plugins/:identifier', component: StubPageComponent },
                    ],
                    withComponentInputBinding()
                ),
                provideHttpClient(),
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
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        try {
            http.verify();
        } finally {
            TestBed.resetTestingModule();
        }
    });

    it('heads the page with the plugin, its version, publisher, source and identifier', async () => {
        await render();

        expect(text(element().querySelector('.store-plugin__name'))).toBe('Weather 1.2.0');
        expect(text(element().querySelector('.store-plugin__summary'))).toBe(
            'Forecasts for the places your organization cares about.'
        );
        expect(text(element().querySelector('.store-plugin__meta'))).toBe('By Acme Labs · From Acme market · weather');
        const publisher = element().querySelector<HTMLAnchorElement>('.store-plugin__meta a')!;
        expect([
            publisher.getAttribute('href'),
            publisher.getAttribute('target'),
            publisher.getAttribute('rel'),
        ]).toEqual(['https://acme.example', '_blank', LINK_REL]);
        expect(element().querySelector<HTMLAnchorElement>('.plugin-page__back')!.getAttribute('href')).toBe(
            '/plugin-store'
        );
    });

    describe('the way back to the Store', () => {
        /** Opens Weather's page the way a Store card does, with the navigation state it hands over. */
        async function openFromStore(state: Record<string, unknown>): Promise<void> {
            harness = await RouterTestingHarness.create('/plugin-store');
            await TestBed.inject(Router).navigateByUrl('/plugin-store/4/weather', { state });
            detectChanges();
            http.expectOne(PLUGIN_URL).flush(buildStorePlugin());
            detectChanges();
        }

        function backHref(): string | null {
            return element().querySelector<HTMLAnchorElement>('.plugin-page__back')!.getAttribute('href');
        }

        it('returns to the search, filters and page the Store showed', async () => {
            await openFromStore({ pluginStoreQuery: { q: 'rain', installed: 'true', page: '2' } });

            expect(backHref()).toBe('/plugin-store?q=rain&installed=true&page=2');
        });

        it.each([
            ['no Store query', {}],
            ['a key the Store does not use', { pluginStoreQuery: { q: 'rain', admin: 'true' } }],
            ['a value that is not text', { pluginStoreQuery: { page: 2 } }],
        ])('returns to the plain Store with %s in the history state', async (_case, state) => {
            await openFromStore(state);

            expect(backHref()).toBe('/plugin-store');
        });
    });

    it('renders the description as Markdown, raw HTML in it as text', async () => {
        await render(buildStorePlugin({ description: '**Hourly** forecasts <script>alert(1)</script>' }));

        const about = section('About')!.querySelector('.store-plugin__markdown')!;
        expect(text(about.querySelector('strong'))).toBe('Hourly');
        expect(about.querySelector('script')).toBeNull();
        expect(text(about)).toContain('<script>alert(1)</script>');
    });

    it("keeps a description link's new tab and rel once Angular has sanitized it, and drops an http link", async () => {
        await render(
            buildStorePlugin({ description: '[Docs](https://weather.acme.example/docs) [old](http://x.example)' })
        );

        expect(links('About')).toEqual([
            ['Docs', 'https://weather.acme.example/docs', '_blank', LINK_REL],
            ['old', null, null, null],
        ]);
    });

    it('says what the release asks for in plain words: permissions, access, outbound hosts and a database', async () => {
        await render();

        expect(text(section('What it asks for')!.querySelector('p'))).toBe('Version 1.2.0');
        expect(tableRows('Permissions for people')).toEqual(['View | See the forecasts.']);
        expect(tableRows('Access to EpicStaff')).toEqual(['Flows | View, Use | Runs the forecast flow.']);
        expect(tableRows('Outbound hosts')).toEqual(['api.weather.example | Fetches the forecasts.']);
        expect(text(section('What it asks for'))).toContain('Has a database of its own');
    });

    it('shows the review warnings of the release', async () => {
        await render();

        expect(
            Array.from(element().querySelectorAll('.store-plugin__warnings li')).map((warning) => text(warning))
        ).toEqual(['Runs code in the sandbox.']);
    });

    it("shows the market's checks and review, and the commit the release was built from", async () => {
        await render();

        expect(facts('Checks and review')).toEqual([
            'Market checks: Passed',
            'Review: Reviewed by a person on Nov 2, 2026',
            'Built from: https://git.acme.example/weather · commit 0123456789abcdef0123456789abcdef01234567 · tag v1.2.0 signed by Acme release key',
        ]);
    });

    it('lists the stable versions newest first, revoked ones marked, each changelog collapsed', async () => {
        await render(
            buildStorePlugin({
                versions: [
                    buildStoreVersion({
                        version: '1.3.0',
                        revoked: { reason: 'Leaks the API key.', replacement_version: '1.3.1' },
                    }),
                    buildStoreVersion({ deprecated: 'Use 1.3.1.' }),
                    buildStoreVersion({ version: '1.1.0', changelog: null }),
                ],
            })
        );

        const entries = Array.from(section('Versions')!.querySelectorAll('.store-plugin__version-entry'));
        expect(
            entries.map((entry) =>
                Array.from(entry.querySelector('.store-plugin__version-head')!.children)
                    .map((part) => text(part))
                    .join(' | ')
            )
        ).toEqual(['1.3.0 | Nov 1, 2026 | Revoked', '1.2.0 | Nov 1, 2026 | Deprecated', '1.1.0 | Nov 1, 2026']);
        expect(text(entries[0].querySelector('p'))).toBe(
            'Revoked by the source: Leaks the API key. Install 1.3.1 instead.'
        );
        const changelog = entries[1].querySelector('details')!;
        expect(changelog.open).toBe(false);
        expect(text(changelog.querySelector('li'))).toBe('Hourly forecasts');
        expect(entries[2].querySelector('details')).toBeNull();
    });

    it('renders what data it sends where as Markdown', async () => {
        await render();

        expect(text(section('What data it sends where')!.querySelector('code'))).toBe('api.weather.example');
    });

    it('links only https addresses, opening in a new tab', async () => {
        await render(
            buildStorePlugin({
                homepage: 'http://weather.acme.example',
                support_url: 'javascript:alert(1)',
                publisher: { name: 'Acme Labs', url: null, git_account: null },
            })
        );

        expect(links('Details')).toEqual([
            ['Privacy policy', 'https://weather.acme.example/privacy', '_blank', LINK_REL],
            ['Source code', 'https://git.acme.example/weather', '_blank', LINK_REL],
            ['Acme market (market source)', 'https://acme.example/market', '_blank', LINK_REL],
        ]);
        expect(element().querySelector('.store-plugin__meta a')).toBeNull();
    });

    describe('images', () => {
        it('shows the screenshots with their captions, leaving out one that fails to load', async () => {
            await render(
                buildStorePlugin({
                    screenshots: [
                        { url: '/api/plugin-store/media/bb22/', caption: 'The forecast board' },
                        { url: '/api/plugin-store/media/cc33/', caption: null },
                    ],
                })
            );
            const images = (): HTMLImageElement[] =>
                Array.from(section('Screenshots')?.querySelectorAll<HTMLImageElement>('img') ?? []);
            expect(images().map((image) => [image.getAttribute('src'), image.getAttribute('alt')])).toEqual([
                ['/api/plugin-store/media/bb22/', 'The forecast board'],
                ['/api/plugin-store/media/cc33/', 'Screenshot 2 of Weather'],
            ]);

            images()[0].dispatchEvent(new Event('error'));
            detectChanges();
            expect(images().map((image) => image.getAttribute('src'))).toEqual(['/api/plugin-store/media/cc33/']);

            images()[0].dispatchEvent(new Event('error'));
            detectChanges();
            expect(section('Screenshots')).toBeNull();
        });

        it("leaves out a screenshot that is not on EpicStaff's own origin", async () => {
            await render(
                buildStorePlugin({ screenshots: [{ url: 'https://market.acme.example/shot.png', caption: 'Shot' }] })
            );

            expect(section('Screenshots')).toBeNull();
        });

        it('shows the placeholder when the icon fails to load', async () => {
            await render();
            const header = element().querySelector('.store-plugin__header')!;
            expect(header.querySelector('img')!.getAttribute('src')).toBe('/api/plugin-store/media/aa11/');

            header.querySelector('img')!.dispatchEvent(new Event('error'));
            detectChanges();

            expect(header.querySelector('img')).toBeNull();
            expect(header.querySelector('.plugin-icon--placeholder')).not.toBeNull();
        });
    });

    describe('installing', () => {
        it('offers no Install to someone who is not a SuperAdmin', async () => {
            await render();

            expect(element().querySelector('app-plugin-store-install-action')).toBeNull();
        });

        it('lets a SuperAdmin install the installable version, opening its review', async () => {
            isSuperadmin = true;
            await render(buildStorePlugin({ version: '1.3.0', installable_version: '1.2.0' }));

            element().querySelector<HTMLButtonElement>('app-plugin-store-install-action button')!.click();
            detectChanges();
            const request = http.expectOne(INSTALL_URL);
            expect(request.request.body).toEqual({ source_id: 4, plugin_identifier: 'weather', version: '1.2.0' });
            expect(text(element().querySelector('[role="status"]'))).toBe(
                'Downloading Weather 1.2.0 from Acme market…'
            );
            const review = buildPackageReview();
            request.flush(review);

            expect(dialogs.opened).toEqual([{ review }]);
        });

        describe('updating', () => {
            const UPDATABLE = buildStorePlugin({
                installed: buildStoreInstalled(),
                update: { version: '1.3.0', index_expired: false },
            });

            function updateButton(): HTMLButtonElement | undefined {
                return Array.from(element().querySelectorAll<HTMLButtonElement>('.store-plugin__actions button')).find(
                    (button) => text(button).startsWith('Update to') || text(button) === 'Downloading…'
                );
            }

            it('lets a SuperAdmin update to the version the source offers, opening its review', async () => {
                isSuperadmin = true;
                await render(UPDATABLE);
                expect(text(updateButton())).toBe('Update to 1.3.0');

                updateButton()!.click();
                detectChanges();
                const request = http.expectOne(INSTALL_URL);
                expect(request.request.body).toEqual({ source_id: 4, plugin_identifier: 'weather', version: '1.3.0' });
                expect(text(updateButton())).toBe('Downloading…');
                expect(text(element().querySelector('[role="status"]'))).toBe(
                    'Downloading Weather 1.3.0 from Acme market…'
                );
                const review = buildPackageReview({ is_upgrade: true });
                request.flush(review);

                expect(dialogs.opened).toEqual([{ review }]);
            });

            it('offers no update to someone who is not a SuperAdmin', async () => {
                await render(UPDATABLE);

                expect(updateButton()).toBeUndefined();
            });
        });

        describe("while the source's listing has expired", () => {
            const EXPIRED_SOURCE = {
                id: 4,
                name: 'Acme market',
                homepage: 'https://acme.example/market',
                index_expired: true,
                index_expires_at: '2026-11-16T12:00:00Z',
            };

            function notice(): HTMLElement | null {
                return element().querySelector<HTMLElement>('.store-plugin__notice');
            }

            /** The tooltip of the action button whose text is `label`. */
            function tooltipOf(label: string): string {
                return harness.fixture.debugElement
                    .queryAll(By.css('.store-plugin__actions button'))
                    .find((button) => text(button.nativeElement as HTMLElement) === label)!
                    .injector.get(MatTooltip).message;
            }

            it('tells anyone that the details may be out of date', async () => {
                await render(buildStorePlugin({ source: EXPIRED_SOURCE }));

                // The time of day is the browser's time zone's.
                expect(text(notice())).toMatch(
                    /^This market's listing expired on Nov 16, 2026, \d{1,2}:\d{2}:00 [AP]M; details may be out of date\.$/
                );
                expect(element().querySelector('app-plugin-store-install-action')).toBeNull();
            });

            it('disables Install for a SuperAdmin, saying why and linking to the sources', async () => {
                isSuperadmin = true;
                await render(buildStorePlugin({ source: EXPIRED_SOURCE }));

                const install = element().querySelector<HTMLButtonElement>('app-plugin-store-install-action button')!;
                // It keeps the focus, so its tooltip and the notice it points to stay reachable from the keyboard.
                expect(install.disabled).toBe(false);
                expect(install.getAttribute('aria-disabled')).toBe('true');
                expect(tooltipOf('Install')).toBe("The market's listing expired; sync the source first");
                // The tooltip adds its own description next to the notice.
                expect(install.getAttribute('aria-describedby')!.split(' ')).toContain(notice()!.id);
                expect(text(notice())).toContain(
                    'Installs and updates from Acme market are refused until it syncs a current listing. Go to ' +
                        'market sources'
                );
                expect(notice()!.querySelector('a')!.getAttribute('href')).toBe('/workspace/plugin-market/sources');

                install.click();
                detectChanges();
                // afterEach verifies that the click sent no install request.
            });

            it('disables the update too', async () => {
                isSuperadmin = true;
                await render(
                    buildStorePlugin({
                        source: EXPIRED_SOURCE,
                        installed: buildStoreInstalled(),
                        update: { version: '1.3.0', index_expired: true },
                    })
                );

                const update = Array.from(
                    element().querySelectorAll<HTMLButtonElement>('.store-plugin__actions button')
                ).find((button) => text(button) === 'Update to 1.3.0')!;
                expect(update.getAttribute('aria-disabled')).toBe('true');
                expect(tooltipOf('Update to 1.3.0')).toBe("The market's listing expired; sync the source first");
                // The tooltip adds its own description next to the notice.
                expect(update.getAttribute('aria-describedby')!.split(' ')).toContain(notice()!.id);

                update.click();
                detectChanges();
                // afterEach verifies that the click sent no install request.
            });

            it('says nothing of it, and leaves Install enabled, while the listing is current', async () => {
                isSuperadmin = true;
                await render();

                expect(notice()).toBeNull();
                const install = element().querySelector<HTMLButtonElement>('app-plugin-store-install-action button')!;
                expect(install.getAttribute('aria-disabled')).toBeNull();
                expect(install.getAttribute('aria-describedby')).toBeNull();
            });
        });

        it('badges an installed plugin and the organization it is in, with no Install', async () => {
            isSuperadmin = true;
            await render(buildStorePlugin({ installed: buildStoreInstalled(), organization_status: 'added' }));

            expect(
                Array.from(element().querySelectorAll('.store-plugin__badges app-plugin-badge')).map((badge) =>
                    text(badge)
                )
            ).toEqual(['Installed', 'In my organization']);
            expect(element().querySelector('app-plugin-store-install-action button')).toBeNull();
        });

        it('badges no organization outside any organization', async () => {
            await render(buildStorePlugin({ installed: buildStoreInstalled(), organization_status: null }));

            expect(
                Array.from(element().querySelectorAll('.store-plugin__badges app-plugin-badge')).map((badge) =>
                    text(badge)
                )
            ).toEqual(['Installed']);
        });

        it('says when no version is left to install, and offers no Install', async () => {
            isSuperadmin = true;
            await render(
                buildStorePlugin({ installable_version: null, release: buildStoreRelease({ revoked: true }) })
            );

            expect(text(element().querySelector('.store-plugin__notice'))).toBe(
                'No version of Weather can be installed: its source revoked every stable version.'
            );
            expect(element().querySelector('app-plugin-store-install-action')).toBeNull();
        });

        it('says when the installable version is deprecated', async () => {
            await render(buildStorePlugin({ release: buildStoreRelease({ deprecated: 'Use 2.0.' }) }));

            expect(text(element().querySelector('.store-plugin__notice'))).toBe(
                'Version 1.2.0 is deprecated: Use 2.0.'
            );
        });
    });

    describe('loading', () => {
        it('says the plugin is not in the Store when its source no longer lists it', async () => {
            await open();
            http.expectOne(PLUGIN_URL).flush(
                { code: 'market_listing_not_found', message: 'Not listed.' },
                { status: 404, statusText: 'Not Found' }
            );
            detectChanges();

            expect(text(element().querySelector('.plugin-page__empty-title'))).toBe(
                "This plugin isn't in the Plugin store"
            );
            expect(element().querySelector<HTMLAnchorElement>('.plugin-page__empty a')!.getAttribute('href')).toBe(
                '/plugin-store'
            );
        });

        it('asks for nothing at an address whose source is not a number', async () => {
            await open('/plugin-store/acme/weather');

            expect(text(element().querySelector('.plugin-page__empty-title'))).toBe(
                "This plugin isn't in the Plugin store"
            );
        });

        it('says the page could not load, and loads it again on Retry', async () => {
            await open();
            http.expectOne(PLUGIN_URL).flush('Bad gateway', { status: 502, statusText: 'Bad Gateway' });
            detectChanges();

            expect(text(element().querySelector('[role="alert"] span'))).toBe("Couldn't load this plugin.");

            element().querySelector<HTMLButtonElement>('[role="alert"] button')!.click();
            detectChanges();
            http.expectOne(PLUGIN_URL).flush(buildStorePlugin());
            detectChanges();

            expect(element().querySelector('[role="alert"]')).toBeNull();
            expect(text(element().querySelector('.store-plugin__name'))).toBe('Weather 1.2.0');
        });
    });
});
