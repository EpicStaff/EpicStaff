import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogData, ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { Observable, of, Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { MarketSkippedEntry, MarketSource, MarketSourceSync, MarketSyncActivity } from '../../models/market.model';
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
    let toast: { success: Mock; warning: Mock; error: Mock; info: Mock };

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

    function button(name: string, label: string): HTMLButtonElement {
        return Array.from(row(name)!.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => text(candidate) === label
        )!;
    }

    /** The tooltip of the named row's Sync now button. */
    function syncTooltip(name: string): string {
        const target = row(name)!;
        return fixture.debugElement
            .queryAll(By.css('.table-body .table-row button'))
            .find(
                (candidate) =>
                    target.contains(candidate.nativeElement as HTMLElement) &&
                    text(candidate.nativeElement as HTMLElement) === 'Sync now'
            )!
            .injector.get(MatTooltip).message;
    }

    function badges(name: string): string[] {
        return Array.from(row(name)!.querySelectorAll('app-plugin-badge')).map((badge) => text(badge));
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
        toast = { success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() };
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
        vi.useRealTimers();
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

    it('says a source added is syncing now, and says how its first sync ended', () => {
        vi.useFakeTimers();
        openAddMarketSource.mockReturnValue(
            of(
                buildMarketSource({
                    id: 9,
                    name: 'Delta market',
                    url: 'https://delta.example/',
                    sync: buildMarketSourceSync({ activity: 'queued' }),
                })
            )
        );
        render([SYNCED]);

        Array.from(element.querySelectorAll<HTMLButtonElement>('.toolbar button'))
            .find((candidate) => text(candidate) === 'Add source')!
            .click();
        fixture.detectChanges();

        expect(toast.success).toHaveBeenCalledWith(
            'Delta market is added and syncing now. Its plugins show in the Store once it ends.'
        );
        expect(badges('Delta market')).toEqual(['Never synced', 'Waiting to sync']);

        vi.advanceTimersByTime(3_000);
        http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([
            SYNCED,
            buildMarketSource({
                id: 9,
                name: 'Delta market',
                url: 'https://delta.example/',
                sync: buildMarketSourceSync({ status: 'ok', last_attempt_at: '2026-11-17T10:00:00Z' }),
                listing_count: 1,
            }),
        ]);
        fixture.detectChanges();

        expect(badges('Delta market')).toEqual(['OK']);
        expect(toast.success).toHaveBeenLastCalledWith('Delta market is synced: 1 plugin listed.');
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
            return row('Acme market')!.querySelector<HTMLButtonElement>(
                'app-market-skipped-entries button[aria-expanded]'
            );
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

            expect(row('Beacon market')!.querySelector('app-market-skipped-entries')).toBeNull();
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

    describe('a sync under way', () => {
        const ACME_SYNC_URL = `${SOURCES_URL}4/sync/`;
        const OK_AT_TEN = { status: 'ok', last_attempt_at: '2026-11-17T10:00:00Z' } as const;

        function acme(activity: MarketSyncActivity, overrides: Partial<MarketSourceSync> = {}): MarketSource {
            return buildMarketSource({ sync: buildMarketSourceSync({ activity, ...overrides }) });
        }

        function beacon(activity: MarketSyncActivity, overrides: Partial<MarketSourceSync> = {}): MarketSource {
            return { ...SYNCED, sync: { ...SYNCED.sync, activity, ...overrides } };
        }

        /** Answers the list read the page sends once three more seconds pass. */
        function answerNextRead(sources: MarketSource[]): void {
            vi.advanceTimersByTime(3_000);
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush(sources);
            fixture.detectChanges();
        }

        function syncNow(name: string, answer: MarketSource): void {
            clickInRow(name, 'Sync now');
            http.expectOne({ url: `${SOURCES_URL}${answer.id}/sync/`, method: 'POST' }).flush(answer, {
                status: 202,
                statusText: 'Accepted',
            });
            fixture.detectChanges();
        }

        beforeEach(() => vi.useFakeTimers());

        it('queues a sync, reads the list every 3 seconds while it runs, and says how it ended', () => {
            render([acme('idle')]);

            syncNow('Acme market', acme('queued'));

            expect(badges('Acme market')).toEqual(['Never synced', 'Waiting to sync']);
            vi.advanceTimersByTime(2_999);
            http.expectNone(SOURCES_URL);

            answerNextRead([acme('running')]);
            expect(badges('Acme market')).toEqual(['Never synced', 'Syncing…']);
            expect(toast.success).not.toHaveBeenCalled();

            answerNextRead([acme('idle', { ...OK_AT_TEN, last_success_at: '2026-11-17T10:00:00Z' })]);
            expect(badges('Acme market')).toEqual(['OK']);
            expect(toast.success).toHaveBeenCalledExactlyOnceWith('Acme market is synced: 0 plugins listed.');

            vi.advanceTimersByTime(30_000);
            http.expectNone(SOURCES_URL);
        });

        it('makes Sync now wait while a sync is under way, keeping the focus and saying why', () => {
            render([acme('idle')]);
            syncNow('Acme market', acme('running'));

            const syncButton = button('Acme market', 'Sync now');
            expect(syncButton.disabled).toBe(false);
            expect(syncButton.getAttribute('aria-disabled')).toBe('true');
            expect(syncTooltip('Acme market')).toBe('A sync of this source is already under way');
            syncButton.click();
            fixture.detectChanges();
            http.expectNone(ACME_SYNC_URL);

            answerNextRead([acme('idle', OK_AT_TEN)]);

            expect(button('Acme market', 'Sync now').getAttribute('aria-disabled')).toBeNull();
        });

        it('says why the sync failed once it ends failing, keeping the last good listing', () => {
            render([SYNCED]);

            syncNow('Beacon market', beacon('running'));
            answerNextRead([
                beacon('idle', {
                    status: 'failing',
                    last_attempt_at: '2026-11-17T10:00:00Z',
                    error_code: 'market_over_limit',
                    error_message:
                        'Checking index.json used more than 30 seconds of CPU time; EpicStaff stopped it. The last ' +
                        'good listing is kept.',
                }),
            ]);

            expect(badges('Beacon market')).toEqual(['Failing']);
            expect(text(row('Beacon market')!.querySelector('.sources__listings'))).toBe('7');
            expect(toast.warning).toHaveBeenCalledExactlyOnceWith(
                "Couldn't sync Beacon market: Checking index.json used more than 30 seconds of CPU time; EpicStaff " +
                    'stopped it. The last good listing is kept.'
            );
        });

        it('follows a scheduled sync under way when the page opens, its row saying how it ended, with no toast', () => {
            render([acme('running'), beacon('idle')]);

            expect(badges('Acme market')).toEqual(['Never synced', 'Syncing…']);
            expect(row('Acme market')!.querySelector('[aria-live="polite"] app-plugin-badge')).not.toBeNull();

            answerNextRead([acme('idle', OK_AT_TEN), beacon('idle')]);

            expect(badges('Acme market')).toEqual(['OK']);
            expect(toast.success).not.toHaveBeenCalled();
            vi.advanceTimersByTime(30_000);
            http.expectNone(SOURCES_URL);
        });

        it('reads the list once per 3 seconds however many syncs are under way, and toasts only its own', () => {
            render([acme('running'), beacon('idle'), buildMarketSource({ id: 6, name: 'Comet market' })]);
            syncNow('Beacon market', beacon('queued'));

            answerNextRead([acme('running'), beacon('running'), buildMarketSource({ id: 6, name: 'Comet market' })]);
            answerNextRead([
                acme('idle', OK_AT_TEN),
                beacon('idle'),
                buildMarketSource({ id: 6, name: 'Comet market' }),
            ]);

            expect(toast.success).toHaveBeenCalledExactlyOnceWith('Beacon market is synced: 7 plugins listed.');
        });

        // A list asked for before the sync ended, answered after a newer read, must not undo what that read showed.
        it('keeps the newest read of a source when an older list answers late', () => {
            render([acme('idle'), beacon('idle')]);
            syncNow('Acme market', acme('running'));

            clickInRow('Beacon market', 'Sync now');
            http.expectOne(`${SOURCES_URL}5/sync/`).flush('Server error', {
                status: 500,
                statusText: 'Internal Server Error',
            });
            // The failed sync reloads the list; that answer is held back while the next read runs.
            const lateList = http.expectOne({ url: SOURCES_URL, method: 'GET' });
            vi.advanceTimersByTime(3_000);
            const reads = http.match({ url: SOURCES_URL, method: 'GET' });
            expect(reads).toHaveLength(1);
            reads[0].flush([acme('idle', OK_AT_TEN), beacon('idle')]);
            fixture.detectChanges();
            lateList.flush([acme('running'), beacon('idle')]);
            fixture.detectChanges();

            expect(badges('Acme market')).toEqual(['OK']);
            expect(toast.success).toHaveBeenCalledExactlyOnceWith('Acme market is synced: 0 plugins listed.');
            vi.advanceTimersByTime(30_000);
            http.expectNone(SOURCES_URL);
        });

        it.each<[string, MarketSyncActivity, string]>([
            ['still running', 'running', 'Acme market is still syncing.'],
            ['still queued', 'queued', 'Acme market is still waiting for the background worker.'],
        ])('stops after 10 minutes with the sync %s, and says to refresh later', (_case, activity, expected) => {
            render([acme('idle')]);
            syncNow('Acme market', acme(activity));

            // 199 reads, 3 seconds apart, the sync still under way.
            for (let read = 1; read < 200; read++) answerNextRead([acme(activity)]);
            vi.advanceTimersByTime(3_000);
            // Whether the read due at 10 minutes goes out first is the timers' order; it changes nothing.
            http.match(SOURCES_URL).forEach((request) => request.flush([acme(activity)]));

            expect(toast.info).toHaveBeenCalledExactlyOnceWith(
                `${expected} Refresh the page later to see how the sync ended.`
            );
            vi.advanceTimersByTime(60_000);
            http.expectNone(SOURCES_URL);
            expect(toast.success).not.toHaveBeenCalled();
        });

        it('stops reading once the page is left', () => {
            render([acme('running')]);
            answerNextRead([acme('running')]);

            fixture.destroy();
            vi.advanceTimersByTime(60_000);

            http.expectNone(SOURCES_URL);
        });

        it('stops reading once the only source under way is removed', () => {
            render([acme('running')]);

            clickInRow('Acme market', 'Remove');
            http.expectOne({ url: `${SOURCES_URL}4/`, method: 'DELETE' }).flush(null, {
                status: 204,
                statusText: 'No Content',
            });
            vi.advanceTimersByTime(60_000);

            http.expectNone(SOURCES_URL);
        });

        it.each([
            ['no answer', 0, 'Unknown Error'],
            ['a server error', 502, 'Bad Gateway'],
        ])('tries again at the next read when a read gets %s', (_case, status, statusText) => {
            render([acme('idle')]);
            syncNow('Acme market', acme('running'));

            vi.advanceTimersByTime(3_000);
            http.expectOne(SOURCES_URL).flush(null, { status, statusText });
            answerNextRead([acme('idle', OK_AT_TEN)]);

            expect(toast.error).not.toHaveBeenCalled();
            expect(toast.success).toHaveBeenCalledExactlyOnceWith('Acme market is synced: 0 plugins listed.');
        });

        it('stops reading with one toast when a read is refused', () => {
            render([acme('running'), beacon('running')]);

            vi.advanceTimersByTime(3_000);
            http.expectOne(SOURCES_URL).flush(
                { status_code: 403, code: 'permission_denied', message: 'Forbidden.' },
                { status: 403, statusText: 'Forbidden' }
            );
            vi.advanceTimersByTime(60_000);

            http.expectNone(SOURCES_URL);
            expect(toast.error).toHaveBeenCalledExactlyOnceWith(PLUGIN_ERROR_MESSAGES.permission_denied);
        });
    });

    describe('schedule and expiry', () => {
        beforeEach(() => {
            vi.useFakeTimers();
            vi.setSystemTime(new Date('2026-11-17T10:00:00Z'));
        });

        function lastSyncText(name: string): string | null {
            const next = row(name)!.querySelector('.sources__next-sync');
            return next ? text(next) : null;
        }

        it.each([
            ['in 42 minutes', '2026-11-17T10:42:00Z', 'Next sync in 42 min'],
            ['in under a minute', '2026-11-17T10:00:30Z', 'Next sync in 1 min'],
            ['in 1 hour 30 minutes', '2026-11-17T11:30:00Z', 'Next sync in 1 h 30 min'],
            ['in exactly 2 hours', '2026-11-17T12:00:00Z', 'Next sync in 2 h'],
            ['a moment ago', '2026-11-17T09:59:00Z', 'Next sync due now'],
        ])('says when the next scheduled sync is, %s', (_case, nextScheduledAt, expected) => {
            render([
                buildMarketSource({
                    sync: buildMarketSourceSync({ status: 'ok', next_scheduled_at: nextScheduledAt }),
                }),
            ]);

            expect(lastSyncText('Acme market')).toBe(expected);
        });

        it('says the scheduled sync is overdue, and why that may be', () => {
            render([
                buildMarketSource({
                    sync: buildMarketSourceSync({
                        status: 'ok',
                        next_scheduled_at: '2026-11-17T09:30:00Z',
                        overdue: true,
                    }),
                }),
            ]);

            expect(lastSyncText('Acme market')).toBe('Scheduled sync overdue');
            expect(row('Acme market')!.querySelector('.sources__next-sync')!.getAttribute('tabindex')).toBe('0');
        });

        it('says the next sync is due now while no time is set for it', () => {
            render([buildMarketSource({ sync: buildMarketSourceSync({ status: 'ok', next_scheduled_at: null }) })]);

            expect(lastSyncText('Acme market')).toBe('Next sync due now');
        });

        it.each<[string, MarketSyncActivity]>([
            ['queued', 'queued'],
            ['running', 'running'],
        ])('says nothing of the next sync while a sync is %s', (_case, activity) => {
            render([
                buildMarketSource({
                    sync: buildMarketSourceSync({ activity, next_scheduled_at: '2026-11-17T10:42:00Z', overdue: true }),
                }),
            ]);

            expect(lastSyncText('Acme market')).toBeNull();
        });

        it('counts down to the next sync on its own, then says it is due, then overdue', () => {
            render([
                buildMarketSource({
                    sync: buildMarketSourceSync({ status: 'ok', next_scheduled_at: '2026-11-17T10:02:00Z' }),
                }),
            ]);
            expect(lastSyncText('Acme market')).toBe('Next sync in 2 min');

            vi.advanceTimersByTime(60_000);
            fixture.detectChanges();
            expect(lastSyncText('Acme market')).toBe('Next sync in 1 min');

            vi.advanceTimersByTime(60_000);
            fixture.detectChanges();
            expect(lastSyncText('Acme market')).toBe('Next sync due now');

            // 15 minutes late with nothing queued: the server's rule for overdue.
            vi.advanceTimersByTime(15 * 60_000);
            fixture.detectChanges();
            expect(lastSyncText('Acme market')).toBe('Next sync due now');
            vi.advanceTimersByTime(60_000);
            fixture.detectChanges();
            expect(lastSyncText('Acme market')).toBe('Scheduled sync overdue');
            http.expectNone(SOURCES_URL);
        });

        it('badges a source whose listing expired, and says what that still allows', () => {
            render([
                buildMarketSource({
                    sync: buildMarketSourceSync({
                        status: 'ok',
                        stale: true,
                        index_expires_at: '2026-11-16T12:00:00Z',
                    }),
                }),
            ]);

            expect(badges('Acme market')).toEqual(['OK', 'Stale']);
            expect(
                row('Acme market')!.querySelectorAll('app-plugin-badge')[1].querySelector('.plugin-badge--warning')
            ).not.toBeNull();
            // The time of day is the browser's time zone's.
            expect(text(row('Acme market')!.querySelector('.sources__stale'))).toMatch(
                new RegExp(
                    "^The market's listing expired on Nov 16, 2026, \\d{1,2}:\\d{2}:00 [AP]M\\. Plugins stay listed; " +
                        'installs and updates are refused until a sync brings a current listing\\.$'
                )
            );
        });

        it('shows no Stale badge while the listing is current', () => {
            render([
                buildMarketSource({
                    sync: buildMarketSourceSync({ status: 'ok', index_expires_at: '2026-12-16T08:00:00Z' }),
                }),
            ]);

            expect(badges('Acme market')).toEqual(['OK']);
            expect(row('Acme market')!.querySelector('.sources__stale')).toBeNull();
        });
    });

    describe('update policy', () => {
        const AUTOMATIC = buildMarketSource({ ...SYNCED, update_policy: 'automatic' });

        /** The text of the named row's Updates select. */
        function policy(name: string): string {
            return text(row(name)!.querySelector('.sources__updates app-select button'));
        }

        /** Opens the named row's Updates select and picks `option`. */
        function choosePolicy(name: string, option: string): void {
            row(name)!.querySelector<HTMLButtonElement>('.sources__updates app-select button')!.click();
            fixture.detectChanges();
            const panel = TestBed.inject(OverlayContainer).getContainerElement();
            Array.from(panel.querySelectorAll<HTMLButtonElement>('.selector__option'))
                .find((candidate) => text(candidate.querySelector('.selector__text')) === option)!
                .click();
            fixture.detectChanges();
        }

        function expectPatch(sourceId: number): ReturnType<HttpTestingController['expectOne']> {
            return http.expectOne({ url: `${SOURCES_URL}${sourceId}/`, method: 'PATCH' });
        }

        it("shows each source's update policy, named by its row", () => {
            render([NEVER_SYNCED, AUTOMATIC]);

            expect(policy('Acme market')).toBe('Manual');
            expect(policy('Beacon market')).toBe('Automatic when nothing new');
            const trigger = row('Acme market')!.querySelector('.sources__updates app-select button')!;
            const [labelId] = trigger.getAttribute('aria-labelledby')!.split(' ');
            expect(text(element.querySelector(`#${labelId}`))).toBe('Updates of Acme market');
        });

        it('explains the rule before a source updates automatically, then saves it and says so', () => {
            render([NEVER_SYNCED]);

            choosePolicy('Acme market', 'Automatic when nothing new');

            const question = confirm.mock.calls[0][0];
            expect(question.message).toContain('<strong>Acme market</strong>');
            expect(question.message).toContain(
                'only when that version asks for nothing new: no new access, outbound hosts, public addresses, user ' +
                    'permissions, settings, database, backend or signer, no database migrations or upgrade hook, and ' +
                    'no change to its name, description, publisher, icons, app menu or the texts it shows. Any other ' +
                    'version waits for your review.'
            );
            expect(question.caution).toBe(
                'EpicStaff cancels a failed automatic update by itself, so the previous version runs again, unless ' +
                    'someone has started a restore of it. SuperAdmins are emailed about it. The change applies from ' +
                    'the next sync.'
            );
            const patch = expectPatch(4);
            expect(patch.request.body).toEqual({ update_policy: 'automatic' });
            patch.flush({ ...NEVER_SYNCED, update_policy: 'automatic' });
            fixture.detectChanges();

            expect(policy('Acme market')).toBe('Automatic when nothing new');
            expect(toast.success).toHaveBeenCalledWith(
                'Plugins from Acme market now update automatically when a version asks for nothing new, from the ' +
                    'next sync.'
            );
        });

        it.each<ConfirmationResult>([false, 'close'])(
            'keeps the source manual when automatic updates are not confirmed (%s)',
            (answer) => {
                const answers = new Subject<ConfirmationResult>();
                confirm.mockReturnValue(answers);
                render([NEVER_SYNCED]);

                choosePolicy('Acme market', 'Automatic when nothing new');
                expect(policy('Acme market')).toBe('Automatic when nothing new');
                answers.next(answer);
                answers.complete();
                fixture.detectChanges();

                expect(policy('Acme market')).toBe('Manual');
                // afterEach: no PATCH was sent.
            }
        );

        it('makes a source manual at once, without asking', () => {
            render([AUTOMATIC]);

            choosePolicy('Beacon market', 'Manual');

            expect(confirm).not.toHaveBeenCalled();
            const patch = expectPatch(5);
            expect(patch.request.body).toEqual({ update_policy: 'manual' });
            patch.flush({ ...AUTOMATIC, update_policy: 'manual' });
            fixture.detectChanges();

            expect(policy('Beacon market')).toBe('Manual');
            expect(toast.success).toHaveBeenCalledWith(
                'Plugins from Beacon market now wait for your review before they update.'
            );
        });

        it('sends nothing when the policy picked is the one the source has', () => {
            render([AUTOMATIC]);

            choosePolicy('Beacon market', 'Automatic when nothing new');

            expect(confirm).not.toHaveBeenCalled();
            // afterEach: no PATCH was sent.
        });

        it('says why a change was refused, and shows the list as it is now', () => {
            render([NEVER_SYNCED, SYNCED]);

            choosePolicy('Acme market', 'Automatic when nothing new');
            expectPatch(4).flush(
                { status_code: 404, code: 'market_source_not_found', message: 'Not found.' },
                { status: 404, statusText: 'Not Found' }
            );
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([SYNCED]);
            fixture.detectChanges();

            expect(toast.error).toHaveBeenCalledWith(PLUGIN_ERROR_MESSAGES.market_source_not_found);
            expect(rowNames()).toEqual(['Beacon market']);
            expect(policy('Beacon market')).toBe('Manual');
        });

        it('waits while the change is saved, and goes back to the policy the source has when it fails', () => {
            render([NEVER_SYNCED]);
            const trigger = () =>
                row('Acme market')!.querySelector<HTMLButtonElement>('.sources__updates app-select button')!;

            choosePolicy('Acme market', 'Automatic when nothing new');
            const patch = expectPatch(4);
            expect(policy('Acme market')).toBe('Automatic when nothing new');
            expect(trigger().disabled).toBe(true);

            patch.flush(
                { status_code: 500, code: 'internal_error', message: 'Server error.' },
                { status: 500, statusText: 'Internal Server Error' }
            );
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([NEVER_SYNCED]);
            fixture.detectChanges();

            expect(toast.error).toHaveBeenCalledTimes(1);
            expect(policy('Acme market')).toBe('Manual');
            expect(trigger().disabled).toBe(false);
        });

        it('names the source in the question as text, never as markup', () => {
            render([buildMarketSource({ name: '<img src=x onerror=alert(1)>' })]);

            choosePolicy('<img src=x onerror=alert(1)>', 'Automatic when nothing new');
            expectPatch(4).flush(buildMarketSource({ update_policy: 'automatic' }));

            expect(confirm.mock.calls[0][0].message).toContain('<strong>&lt;img src=x onerror=alert(1)&gt;</strong>');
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
