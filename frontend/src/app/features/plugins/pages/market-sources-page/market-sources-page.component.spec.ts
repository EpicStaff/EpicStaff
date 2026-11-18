import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogData, ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { Observable, of } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { MarketSkippedEntry, MarketSource } from '../../models/market.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import { buildMarketSource, buildMarketSourceSync } from '../../testing/plugin-fixtures';
import { PLUGIN_ERROR_MESSAGES } from '../../utils/plugin-error-message.util';
import { MarketSourcesPageComponent } from './market-sources-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const SOURCES_URL = '/api/admin/plugin-market-sources/';
const NEVER_SYNCED = buildMarketSource({ id: 4, name: 'Acme market' });
const SYNCED = buildMarketSource({
    id: 5,
    name: 'Beacon market',
    url: 'https://beacon.example/',
    sync: buildMarketSourceSync({
        status: 'ok',
        last_attempt_at: '2026-11-17T08:00:00Z',
        last_success_at: '2026-11-17T08:00:00Z',
        index_sequence: 12,
    }),
    listing_count: 7,
});
const FAILING = buildMarketSource({
    id: 6,
    name: 'Comet market',
    url: 'https://comet.example/',
    sync: buildMarketSourceSync({
        status: 'failing',
        last_attempt_at: '2026-11-17T08:00:00Z',
        last_success_at: null,
        error_code: 'market_signature_invalid',
        // After the market rotated its key without the new one being pinned.
        error_message: 'index.json is signed with key 0F1E2D3C4B5A6978, which is not trusted.',
    }),
});

describe('MarketSourcesPageComponent', () => {
    let fixture: ComponentFixture<MarketSourcesPageComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let confirm: Mock<(options: ConfirmationDialogData) => Observable<ConfirmationResult>>;
    let openAddMarketSource: Mock<() => Observable<MarketSource | undefined>>;
    let toast: { success: Mock; warning: Mock; error: Mock };

    function text(node: Element | null | undefined): string {
        return node?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
    }

    function render(sources: MarketSource[]): void {
        fixture = TestBed.createComponent(MarketSourcesPageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush(sources);
        fixture.detectChanges();
    }

    function row(name: string): HTMLElement | undefined {
        return Array.from(element.querySelectorAll<HTMLElement>('.table-body .table-row')).find((candidate) =>
            text(candidate.querySelector('.sources__name')).includes(name)
        );
    }

    function rowNames(): string[] {
        return Array.from(element.querySelectorAll('.table-body .sources__name')).map((name) => text(name));
    }

    function clickInRow(name: string, label: string): void {
        const target = Array.from(row(name)!.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => text(candidate) === label
        )!;
        target.click();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        confirm = vi.fn(() => of<ConfirmationResult>(true));
        openAddMarketSource = vi.fn(() => of<MarketSource | undefined>(undefined));
        toast = { success: vi.fn(), warning: vi.fn(), error: vi.fn() };
        TestBed.configureTestingModule({
            imports: [MarketSourcesPageComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: PluginDialogsService, useValue: { openAddMarketSource } },
                { provide: ToastService, useValue: toast },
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

    it("shows each source's address, sync status and plugin count, and why a failing one fails", () => {
        render([NEVER_SYNCED, SYNCED, FAILING]);

        expect(text(row('Acme market')!.querySelector('.sources__url'))).toBe('https://market.acme.example/');
        expect(text(row('Acme market')!.querySelector('app-plugin-badge'))).toBe('Never synced');
        expect(text(row('Acme market')!.querySelector('.sources__failure'))).toBe('');
        expect(text(row('Beacon market')!.querySelector('app-plugin-badge'))).toBe('OK');
        expect(text(row('Beacon market')!.querySelector('.sources__listings'))).toBe('7');
        expect(text(row('Comet market')!.querySelector('app-plugin-badge'))).toBe('Failing');
        expect(text(row('Comet market')!.querySelector('.sources__failure'))).toBe(
            'index.json is signed with key 0F1E2D3C4B5A6978, which is not trusted.'
        );
        expect(text(row('Comet market')!.querySelector('.sources__last-success'))).toBe('No good sync yet');
    });

    it.each([
        // The server's detail is the only record of what went wrong, so it is shown as stored.
        [
            'market_signature_invalid',
            'index.json is signed with key 0F1E2D3C4B5A6978, which is not trusted.',
            'index.json is signed with key 0F1E2D3C4B5A6978, which is not trusted.',
        ],
        [
            'market_invalid',
            'index.json: plugins[2].versions[0].package.sha256: not 64 lowercase hex characters',
            'index.json: plugins[2].versions[0].package.sha256: not 64 lowercase hex characters',
        ],
        ['market_signature_invalid', null, PLUGIN_ERROR_MESSAGES.market_signature_invalid],
        ['market_signature_invalid', '', PLUGIN_ERROR_MESSAGES.market_signature_invalid],
        [null, null, 'The last sync failed.'],
    ] as const)('for a stored %s failure with detail %s, says: %s', (code, detail, expected) => {
        render([
            buildMarketSource({
                sync: buildMarketSourceSync({
                    status: 'failing',
                    last_attempt_at: '2026-11-17T08:00:00Z',
                    error_code: code,
                    error_message: detail,
                }),
            }),
        ]);

        expect(text(row('Acme market')!.querySelector('.sources__failure'))).toBe(expected);
    });

    it('shows the source as a sync left it', () => {
        render([NEVER_SYNCED, SYNCED]);

        clickInRow('Acme market', 'Sync now');
        const sync = http.expectOne(`${SOURCES_URL}4/sync/`);
        expect(sync.request.method).toBe('POST');
        sync.flush(
            buildMarketSource({
                id: 4,
                name: 'Acme market',
                sync: buildMarketSourceSync({
                    status: 'ok',
                    last_attempt_at: '2026-11-17T10:00:00Z',
                    last_success_at: '2026-11-17T10:00:00Z',
                    index_sequence: 1,
                }),
                listing_count: 3,
            })
        );
        fixture.detectChanges();

        expect(text(row('Acme market')!.querySelector('app-plugin-badge'))).toBe('OK');
        expect(text(row('Acme market')!.querySelector('.sources__listings'))).toBe('3');
        expect(toast.success).toHaveBeenCalledWith('Acme market is synced: 3 plugins listed.');
    });

    it('says why a sync failed when the market fails: the server answers with the source failing, not an error', () => {
        render([SYNCED]);

        clickInRow('Beacon market', 'Sync now');
        http.expectOne(`${SOURCES_URL}5/sync/`).flush({
            ...SYNCED,
            sync: {
                ...SYNCED.sync,
                status: 'failing',
                last_attempt_at: '2026-11-17T10:00:00Z',
                error_code: 'market_unreachable',
                error_message: 'Timed out after 10 s reading index.json.',
            },
        });
        fixture.detectChanges();

        expect(text(row('Beacon market')!.querySelector('app-plugin-badge'))).toBe('Failing');
        expect(text(row('Beacon market')!.querySelector('.sources__failure'))).toBe(
            'Timed out after 10 s reading index.json.'
        );
        // The last good listings stay: the count is the one of the last good sync.
        expect(text(row('Beacon market')!.querySelector('.sources__listings'))).toBe('7');
        expect(toast.warning).toHaveBeenCalledWith(
            "Couldn't sync Beacon market: Timed out after 10 s reading index.json."
        );
    });

    it('shows the list as it is now when the source to sync no longer exists', () => {
        render([NEVER_SYNCED, SYNCED]);

        clickInRow('Acme market', 'Sync now');
        http.expectOne(`${SOURCES_URL}4/sync/`).flush(
            { status_code: 404, code: 'market_source_not_found', message: 'Not found.' },
            { status: 404, statusText: 'Not Found' }
        );
        http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([SYNCED]);
        fixture.detectChanges();

        expect(toast.error).toHaveBeenCalledWith(PLUGIN_ERROR_MESSAGES.market_source_not_found);
        expect(rowNames()).toEqual(['Beacon market']);
    });

    it('removes a source once the removal is confirmed', () => {
        render([NEVER_SYNCED, SYNCED]);

        clickInRow('Acme market', 'Remove');
        const removal = http.expectOne(`${SOURCES_URL}4/`);
        expect(removal.request.method).toBe('DELETE');
        removal.flush(null, { status: 204, statusText: 'No Content' });
        fixture.detectChanges();

        expect(rowNames()).toEqual(['Beacon market']);
        expect(toast.success).toHaveBeenCalledWith('Acme market is removed.');
    });

    it.each<ConfirmationResult>([false, 'close'])(
        'keeps the source when the removal is not confirmed (%s)',
        (answer) => {
            confirm.mockReturnValue(of(answer));
            render([NEVER_SYNCED]);

            clickInRow('Acme market', 'Remove');

            expect(rowNames()).toEqual(['Acme market']);
        }
    );

    it('names the source in the removal question as text, never as markup', () => {
        render([buildMarketSource({ name: '<img src=x onerror=alert(1)>' })]);

        clickInRow('<img src=x onerror=alert(1)>', 'Remove');
        http.expectOne(`${SOURCES_URL}4/`).flush(null, { status: 204, statusText: 'No Content' });

        expect(confirm.mock.calls[0][0].message).toContain('<strong>&lt;img src=x onerror=alert(1)&gt;</strong>');
    });

    it.each([
        ['alpha market', ['alpha market', 'Beacon market', 'Comet market']],
        ['Bravo market', ['Beacon market', 'Bravo market', 'Comet market']],
        ['delta market', ['Beacon market', 'Comet market', 'delta market']],
    ])('lists the added source %s where the server would: by name, ignoring case', (name, expected) => {
        openAddMarketSource.mockReturnValue(of(buildMarketSource({ id: 9, name, url: 'https://added.example/' })));
        render([SYNCED, FAILING]);

        Array.from(element.querySelectorAll<HTMLButtonElement>('.toolbar button'))
            .find((candidate) => text(candidate) === 'Add source')!
            .click();
        fixture.detectChanges();

        expect(rowNames()).toEqual(expected);
        expect(text(row(name)!.querySelector('app-plugin-badge'))).toBe('Never synced');
    });

    describe('skipped index entries', () => {
        const NEEDS_NEWER: MarketSkippedEntry = {
            plugin_id: 'weather',
            version: '2.0.0',
            whole_plugin: false,
            problems: [
                {
                    loc: 'index.plugins[0].versions[1].platform.hook_api',
                    message: 'needs hook API 3, this EpicStaff has 2',
                },
            ],
        };
        const INVALID_PLUGIN: MarketSkippedEntry = {
            plugin_id: 'tides',
            version: null,
            whole_plugin: true,
            problems: [
                { loc: 'index.plugins[1].name', message: 'must not be empty' },
                { loc: 'index.plugins[1].versions', message: 'must list at least one version' },
            ],
        };

        function withSkipped(
            count: number,
            entries: MarketSkippedEntry[],
            status: 'ok' | 'failing' = 'ok'
        ): MarketSource {
            return buildMarketSource({
                sync: buildMarketSourceSync({
                    status,
                    last_attempt_at: '2026-11-17T08:00:00Z',
                    last_success_at: '2026-11-17T07:00:00Z',
                    error_code: status === 'failing' ? 'market_unreachable' : null,
                    index_sequence: 3,
                    skipped_entry_count: count,
                    skipped_entries: entries,
                }),
                listing_count: 4,
            });
        }

        function toggle(): HTMLButtonElement | null {
            return row('Acme market')!.querySelector<HTMLButtonElement>('button[aria-expanded]');
        }

        function details(): HTMLElement | null {
            const id = toggle()?.getAttribute('aria-controls');
            return id ? element.querySelector<HTMLElement>(`[id="${id}"]`) : null;
        }

        function itemTexts(): string[] {
            return Array.from(details()?.querySelectorAll(':scope > ul > li') ?? [])
                .map((item) => [
                    text(item.querySelector(':scope > span')),
                    ...Array.from(item.querySelectorAll(':scope > ul > li')).map((problem) => text(problem)),
                ])
                .map((parts) => parts.join(' | '));
        }

        function expand(): void {
            toggle()!.click();
            fixture.detectChanges();
        }

        it('shows nothing when the last good sync left nothing out', () => {
            render([SYNCED]);

            expect(row('Beacon market')!.querySelector('button[aria-expanded]')).toBeNull();
            expect(text(row('Beacon market'))).not.toContain('skipped');
        });

        it.each([
            [1, '1 entry skipped: it needs a newer EpicStaff or is invalid'],
            [2, '2 entries skipped: they need a newer EpicStaff or are invalid'],
        ])('says %i left out as: %s', (count, expected) => {
            render([withSkipped(count, [NEEDS_NEWER, INVALID_PLUGIN].slice(0, count))]);

            expect(text(toggle())).toBe(expected);
        });

        it('lists the entries and their problems only once opened, and hides them again', () => {
            render([withSkipped(2, [NEEDS_NEWER, INVALID_PLUGIN])]);

            expect(toggle()!.getAttribute('aria-expanded')).toBe('false');
            expect(details()).toBeNull();
            expect(text(row('Acme market'))).not.toContain('weather@2.0.0');

            expand();

            expect(toggle()!.getAttribute('aria-expanded')).toBe('true');
            expect(itemTexts()).toEqual([
                'weather@2.0.0 | index.plugins[0].versions[1].platform.hook_api: needs hook API 3, this EpicStaff has 2',
                'tides (all versions) | index.plugins[1].name: must not be empty | index.plugins[1].versions: must list at least one version',
            ]);
            expect(text(details())).not.toContain('more');

            expand();

            expect(toggle()!.getAttribute('aria-expanded')).toBe('false');
            expect(text(row('Acme market'))).not.toContain('weather@2.0.0');
        });

        it('says how many more were left out than the server lists', () => {
            render([withSkipped(53, [NEEDS_NEWER, INVALID_PLUGIN])]);

            expand();

            expect(itemTexts()).toHaveLength(2);
            expect(text(details())).toMatch(/and 51 more$/);
        });

        it.each<[string, string, MarketSkippedEntry]>([
            [
                'one version',
                'weather@2.0.0',
                { plugin_id: 'weather', version: '2.0.0', whole_plugin: false, problems: [] },
            ],
            [
                'a version it could not read',
                'weather (unreadable version)',
                { plugin_id: 'weather', version: null, whole_plugin: false, problems: [] },
            ],
            [
                'a whole plugin',
                'weather (all versions)',
                { plugin_id: 'weather', version: null, whole_plugin: true, problems: [] },
            ],
            // What was left out is whole_plugin's to say, not whether a version is given.
            [
                'a whole plugin whose entry names a version',
                'weather (all versions)',
                { plugin_id: 'weather', version: '2.0.0', whole_plugin: true, problems: [] },
            ],
            [
                'a whole plugin with no readable id',
                'Unnamed entry (all versions)',
                { plugin_id: null, version: null, whole_plugin: true, problems: [] },
            ],
            [
                'a version with no readable id',
                'Unnamed entry, version 2.0.0',
                { plugin_id: null, version: '2.0.0', whole_plugin: false, problems: [] },
            ],
            [
                'an unreadable version with no readable id',
                'Unnamed entry (unreadable version)',
                { plugin_id: null, version: null, whole_plugin: false, problems: [] },
            ],
        ])('names %s as %s', (_case, expected, entry) => {
            render([withSkipped(1, [entry])]);

            expand();

            expect(itemTexts()).toEqual([expected]);
        });

        it('keeps showing what the last good sync left out while the source is failing', () => {
            render([withSkipped(1, [NEEDS_NEWER], 'failing')]);

            expect(text(toggle())).toBe('1 entry skipped: it needs a newer EpicStaff or is invalid');
        });

        it("shows the market's text as text, never as markup", () => {
            const markup = '<img src=x onerror=alert(1)>';
            render([
                withSkipped(1, [
                    {
                        plugin_id: markup,
                        version: null,
                        whole_plugin: true,
                        problems: [{ loc: markup, message: markup }],
                    },
                ]),
            ]);

            expand();

            expect(itemTexts()).toEqual([`${markup} (all versions) | ${markup}: ${markup}`]);
            expect(details()!.querySelector('img')).toBeNull();
        });
    });

    it('says the list could not load, and loads it again on Retry', () => {
        fixture = TestBed.createComponent(MarketSourcesPageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        http.expectOne(SOURCES_URL).flush('Bad gateway', { status: 502, statusText: 'Bad Gateway' });
        fixture.detectChanges();

        expect(text(element.querySelector('[role="alert"] span'))).toBe("Couldn't load the market sources.");
        expect(element.querySelector('.sources__empty-title')).toBeNull();

        Array.from(element.querySelectorAll<HTMLButtonElement>('[role="alert"] button'))[0].click();
        http.expectOne(SOURCES_URL).flush([SYNCED]);
        fixture.detectChanges();

        expect(element.querySelector('[role="alert"]')).toBeNull();
        expect(rowNames()).toEqual(['Beacon market']);
    });
});
