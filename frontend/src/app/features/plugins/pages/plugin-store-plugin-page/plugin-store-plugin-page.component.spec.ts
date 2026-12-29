import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ConfigService } from '../../../../services/config';
import {
    PluginReviewDialogData,
    PluginReviewDialogResult,
} from '../../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginStoreAddDialogData } from '../../components/plugin-store-add-dialog/plugin-store-add-dialog.component';
import { PluginStoreBuildSource, PluginStoreOrganization, PluginStorePlugin } from '../../models/plugin-store.model';
import { AvailablePluginsStorageService } from '../../services/available-plugins-storage.service';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { buildErrorBody } from '../../testing/plugin-error-fixtures';
import { buildPackageReview } from '../../testing/plugin-fixtures';
import {
    buildBetaStorePlugin,
    buildStoreBuildSource,
    buildStoreInstalled,
    buildStoreOrganization,
    buildStorePlugin,
    buildStoreRelease,
    buildStoreVersion,
} from '../../testing/plugin-store-fixtures';
import { PluginStorePluginPageComponent } from './plugin-store-plugin-page.component';

@Component({ template: '' })
class StubPageComponent {}

/** The review and add dialogs: records what they were opened with; the add dialog closes when the test says so. */
class FakePluginDialogs {
    readonly opened: PluginReviewDialogData[] = [];
    readonly added: PluginStoreAddDialogData[] = [];
    readonly addClosed = new Subject<PluginStoreOrganization | undefined>();

    openReview(data: PluginReviewDialogData): Subject<PluginReviewDialogResult | undefined> {
        this.opened.push(data);
        return new Subject<PluginReviewDialogResult | undefined>();
    }

    openAddToOrganization(data: PluginStoreAddDialogData): Subject<PluginStoreOrganization | undefined> {
        this.added.push(data);
        return this.addClosed;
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
    let appsListReloads: number;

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
        appsListReloads = 0;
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
                { provide: ProfileService, useValue: { currentUserSignal: () => null } },
                {
                    provide: AvailablePluginsStorageService,
                    useValue: {
                        refresh: () => {
                            appsListReloads++;
                            return of([]);
                        },
                    },
                },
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

    it("shows the market's checks and review, who built the release, and the commit it was built from", async () => {
        await render();

        expect(facts('Checks and review')).toEqual([
            'Market checks: Passed',
            'Review: Reviewed by a person on Nov 2, 2026',
            'Build: Built by the market from source',
            'Built from: https://git.acme.example/weather · commit 0123456789abcdef0123456789abcdef01234567 · tag v1.2.0 signed by Acme release key',
        ]);
    });

    describe('who built the release', () => {
        /** The "Build" and "Built from" facts. */
        function buildFacts(): string[] {
            return facts('Checks and review').filter(
                (fact) => fact.startsWith('Build:') || fact.startsWith('Built from:')
            );
        }

        it('says the developer built an uploaded release, with the source they declare as not verified', async () => {
            await render(
                buildStorePlugin({
                    release: buildStoreRelease({
                        build_source: null,
                        build: {
                            by: 'developer',
                            declared_source: {
                                repository: 'https://git.acme.example/weather',
                                commit: 'fedcba9876543210fedcba9876543210fedcba98',
                            },
                        },
                    }),
                })
            );

            expect(buildFacts()).toEqual([
                'Build: Built by the developer The market checked and reviewed the package the developer ' +
                    'uploaded; it did not build it from source. Declared source: https://git.acme.example/weather · ' +
                    'commit fedcba9876543210fedcba9876543210fedcba98 — declared by the developer, not verified.',
                'Built from: Not built from source',
            ]);
        });

        it('says "Not reported" where a release the market built names no source', async () => {
            await render(buildStorePlugin({ release: buildStoreRelease({ build_source: null }) }));

            expect(buildFacts()).toEqual(['Build: Built by the market from source', 'Built from: Not reported']);
        });

        it('shows no Build fact for an older market that does not say, and keeps where it was built from', async () => {
            await render(buildStorePlugin({ release: buildStoreRelease({ build: null }) }));

            expect(buildFacts()).toEqual([
                'Built from: https://git.acme.example/weather · commit 0123456789abcdef0123456789abcdef01234567 · ' +
                    'tag v1.2.0 signed by Acme release key',
            ]);
        });

        it('says "Not reported" when neither who built it nor where from is said', async () => {
            await render(buildStorePlugin({ release: buildStoreRelease({ build: null, build_source: null }) }));

            expect(buildFacts()).toEqual(['Built from: Not reported']);
        });
    });

    describe('a release built from a private repository', () => {
        const SOURCE_NOT_PUBLIC =
            "Source not public This market's review is what you are trusting; the source link can't be checked.";

        function renderBuiltFrom(buildSource: PluginStoreBuildSource): Promise<void> {
            return render(buildStorePlugin({ release: buildStoreRelease({ build_source: buildSource }) }));
        }

        function builtFrom(): string {
            return facts('Checks and review').find((fact) => fact.startsWith('Built from:'))!;
        }

        it('is labelled "Source not public" under where it was built from, saying what the reader trusts', async () => {
            await renderBuiltFrom(buildStoreBuildSource({ visibility: 'private' }));

            expect(builtFrom()).toBe(
                'Built from: https://git.acme.example/weather · commit 0123456789abcdef0123456789abcdef01234567 · ' +
                    `tag v1.2.0 signed by Acme release key ${SOURCE_NOT_PUBLIC}`
            );
        });

        /** As an older market lists it, with no `visibility` at all. */
        function withoutVisibility(): PluginStoreBuildSource {
            const buildSource = buildStoreBuildSource();
            delete buildSource.visibility;
            return buildSource;
        }

        it.each<[string, PluginStoreBuildSource]>([
            ['a public repository', buildStoreBuildSource({ visibility: 'public' })],
            ['a market that says null', buildStoreBuildSource({ visibility: null })],
            ['a market that omits it', withoutVisibility()],
        ])('shows no label for %s', async (_case, buildSource) => {
            await renderBuiltFrom(buildSource);

            expect(builtFrom()).not.toContain('Source not public');
            expect(builtFrom()).not.toContain("can't be checked");
        });
    });

    it('lists the versions newest first, revoked ones marked, each changelog collapsed', async () => {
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

    describe('from a source that offers beta versions', () => {
        function versionHeads(): string[] {
            return Array.from(section('Versions')!.querySelectorAll('.store-plugin__version-head')).map((head) =>
                Array.from(head.children)
                    .map((part) => text(part))
                    .join(' | ')
            );
        }

        it('heads the page with the beta version it offers, badged Beta', async () => {
            await render(buildBetaStorePlugin());

            expect(text(element().querySelector('.store-plugin__name'))).toBe('Weather 1.3.0-beta.1');
            expect(
                Array.from(element().querySelectorAll('.store-plugin__badges app-status-badge')).map((badge) =>
                    text(badge)
                )
            ).toEqual(['Beta']);
        });

        it('badges the beta versions in the version list', async () => {
            await render(buildBetaStorePlugin());

            expect(versionHeads()).toEqual(['1.3.0-beta.1 | Nov 1, 2026 | Beta', '1.2.0 | Nov 1, 2026']);
        });

        it('badges nothing Beta while the page offers a stable version', async () => {
            await render();

            expect(element().querySelector('.store-plugin__badges app-status-badge')).toBeNull();
            expect(versionHeads()).toEqual(['1.2.0 | Nov 1, 2026']);
        });

        it('lets a SuperAdmin install the beta version, saying it is one next to Install', async () => {
            isSuperadmin = true;
            await render(buildBetaStorePlugin());
            const action = element().querySelector('app-plugin-store-install-action')!;
            expect(text(action.querySelector('.install-action__beta'))).toBe('This is a beta version');

            action.querySelector<HTMLButtonElement>('button')!.click();
            detectChanges();
            const request = http.expectOne(INSTALL_URL);
            expect(request.request.body).toEqual({
                source_id: 4,
                plugin_identifier: 'weather',
                version: '1.3.0-beta.1',
            });
            request.flush(buildPackageReview({ version: '1.3.0-beta.1', market_channel: 'beta' }));
        });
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
                update: { version: '1.3.0', channel: 'stable', index_expired: false },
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

            function betaNotice(): HTMLElement | null {
                return element().querySelector<HTMLElement>('.store-plugin__beta');
            }

            it('says a beta update is a beta version next to its button, before it is downloaded', async () => {
                isSuperadmin = true;
                await render(
                    buildStorePlugin({
                        installed: buildStoreInstalled(),
                        update: { version: '1.3.0-beta.1', channel: 'beta', index_expired: false },
                    })
                );

                expect(text(betaNotice())).toBe('This is a beta version');
                expect(updateButton()!.getAttribute('aria-describedby')).toBe(betaNotice()!.id);
            });

            it('says nothing of beta for a stable update', async () => {
                isSuperadmin = true;
                await render(UPDATABLE);

                expect(betaNotice()).toBeNull();
                expect(updateButton()!.getAttribute('aria-describedby')).toBeNull();
            });

            it('describes a beta update that waits for a sync by both the wait and the beta notice', async () => {
                isSuperadmin = true;
                await render(
                    buildStorePlugin({
                        source: {
                            ...buildStorePlugin().source,
                            index_expired: true,
                            index_expires_at: '2026-11-16T12:00:00Z',
                        },
                        installed: buildStoreInstalled(),
                        update: { version: '1.3.0-beta.1', channel: 'beta', index_expired: true },
                    })
                );

                const describedBy = updateButton()!.getAttribute('aria-describedby')!.split(' ');
                expect(describedBy).toHaveLength(2);
                expect(describedBy).toContain(betaNotice()!.id);
                expect(describedBy.every((id) => element().querySelector(`#${id}`) !== null)).toBe(true);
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
                // The notice it points to says why; a tooltip saying it again is left out.
                expect(tooltipOf('Install')).toBe('');
                expect(install.getAttribute('aria-describedby')!.split(' ')).toEqual([notice()!.id]);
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
                        update: { version: '1.3.0', channel: 'stable', index_expired: true },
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

        it('badges an installed plugin, with no Install', async () => {
            isSuperadmin = true;
            await render(buildStorePlugin({ installed: buildStoreInstalled(), organization_status: 'added' }));

            expect(
                Array.from(element().querySelectorAll('.store-plugin__badges app-status-badge')).map((badge) =>
                    text(badge)
                )
            ).toEqual(['Installed']);
            expect(element().querySelector('app-plugin-store-install-action button')).toBeNull();
        });

        describe('while another source or an upload has the plugin id', () => {
            const BLOCKED = buildStorePlugin({
                installed: buildStoreInstalled({ market_source_id: 9, market_source_name: 'Beacon market' }),
                install_blocker: {
                    code: 'installed_from_other_source',
                    source: { id: 9, name: 'Beacon market' },
                    source_url: null,
                },
            });
            const REASON =
                'Installed from Beacon market. A plugin id can be installed from one source only, and updates come ' +
                'only from that source. To switch, delete it permanently on its page in Plugins first.';

            it('makes Install wait for a SuperAdmin, saying why once, in the notice it points to', async () => {
                isSuperadmin = true;
                await render(BLOCKED);

                const notice = element().querySelector<HTMLElement>('#store-plugin-install-blocked')!;
                expect(text(notice)).toBe(REASON);
                const install = element().querySelector<HTMLButtonElement>('app-plugin-store-install-action button')!;
                expect(install.getAttribute('aria-disabled')).toBe('true');
                expect(install.getAttribute('aria-describedby')!.split(' ')).toEqual([notice.id]);
                expect(
                    harness.fixture.debugElement
                        .query(By.css('app-plugin-store-install-action button'))
                        .injector.get(MatTooltip).message
                ).toBe('');
                expect(
                    Array.from(element().querySelectorAll('.store-plugin__badges app-status-badge')).map((badge) =>
                        text(badge)
                    )
                ).toEqual(['Installed from Beacon market']);

                install.click();
                detectChanges();
                // afterEach verifies that the click sent no install request.
            });

            it('says nothing of it to anyone else (the server sends them no blocker)', async () => {
                await render(
                    buildStorePlugin({
                        installed: buildStoreInstalled({ market_source_id: 9, market_source_name: 'Beacon market' }),
                    })
                );

                expect(element().querySelector('#store-plugin-install-blocked')).toBeNull();
                expect(element().querySelector('app-plugin-store-install-action')).toBeNull();
                // The source it is installed from is named for everyone.
                expect(
                    Array.from(element().querySelectorAll('.store-plugin__badges app-status-badge')).map((badge) =>
                        text(badge)
                    )
                ).toEqual(['Installed from Beacon market']);
            });
        });

        it('says when no version is left to install, and offers no Install', async () => {
            isSuperadmin = true;
            await render(
                buildStorePlugin({ installable_version: null, release: buildStoreRelease({ revoked: true }) })
            );

            expect(text(element().querySelector('.store-plugin__notice'))).toBe(
                'No version of Weather can be installed: its source revoked every version it offers.'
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

    describe('in the organization', () => {
        function panel(): HTMLElement | null {
            return element().querySelector<HTMLElement>('.org-panel');
        }

        it("shows the plugin's status in the organization and what the caller may do", async () => {
            await render(
                buildStorePlugin({
                    installed: buildStoreInstalled(),
                    organization_status: 'available',
                    organization: buildStoreOrganization(),
                })
            );

            expect(text(panel()!.querySelector('app-status-badge'))).toBe('Available');
            expect(Array.from(panel()!.querySelectorAll('button')).map((button) => text(button))).toEqual([
                'Add to organization…',
            ]);
        });

        it('shows no panel outside any organization', async () => {
            await render(buildStorePlugin({ installed: buildStoreInstalled(), organization_status: null }));

            expect(panel()).toBeNull();
        });

        it('shows the plugin as the action left it, and reloads the Apps list', async () => {
            await render(
                buildStorePlugin({
                    installed: buildStoreInstalled(),
                    organization_status: 'available',
                    organization: buildStoreOrganization(),
                })
            );

            panel()!.querySelector<HTMLButtonElement>('button')!.click();
            dialogs.addClosed.next(
                buildStoreOrganization({
                    status: 'added',
                    actions: ['remove'],
                    grant: { state: 'active', suspension_cause: null, suspended_at: null, purge_after: null },
                })
            );
            detectChanges();

            expect(text(panel()!.querySelector('app-status-badge'))).toBe('Added');
            expect(Array.from(panel()!.querySelectorAll('button')).map((button) => text(button))).toEqual([
                'Remove from organization…',
            ]);
            expect(appsListReloads).toBe(1);
        });

        it('loads the page again when the panel asks: a dismissed dialog may have been refused', async () => {
            await render(
                buildStorePlugin({
                    installed: buildStoreInstalled(),
                    organization_status: 'available',
                    organization: buildStoreOrganization(),
                })
            );

            panel()!.querySelector<HTMLButtonElement>('button')!.click();
            dialogs.addClosed.next(undefined);
            detectChanges();

            http.expectOne(PLUGIN_URL).flush(buildStorePlugin());
            expect(appsListReloads).toBe(0);
        });

        it("links another source's listing to the one the plugin is installed from", async () => {
            await render(
                buildStorePlugin({
                    installed: buildStoreInstalled({ market_source_id: 9, market_source_name: 'Beacon market' }),
                    organization_status: 'unavailable',
                    organization: null,
                })
            );

            expect(text(panel())).toContain(
                'Installed from Beacon market. Open that listing to add or request it for your organization.'
            );
            expect(panel()!.querySelector('a')!.getAttribute('href')).toBe('/plugin-store/9/weather');
        });
    });

    describe('loading', () => {
        it('says the plugin is not in the Store when its source no longer lists it', async () => {
            await open();
            http.expectOne(PLUGIN_URL).flush(buildErrorBody('market_listing_not_found', 'Not listed.'), {
                status: 404,
                statusText: 'Not Found',
            });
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
