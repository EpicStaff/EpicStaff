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
import { MarketCaCertificatesDialogData } from '../../components/market-ca-certificates-dialog/market-ca-certificates-dialog.component';
import {
    MarketKeyConfirmDialogData,
    MarketKeyConfirmDialogResult,
} from '../../components/market-key-confirm-dialog/market-key-confirm-dialog.component';
import { MarketReadTokenDialogData } from '../../components/market-read-token-dialog/market-read-token-dialog.component';
import {
    MarketCaCertificate,
    MarketSkippedEntry,
    MarketSource,
    MarketSourceSync,
    MarketSyncActivity,
} from '../../models/market.model';
import { PluginDialogsService } from '../../services/plugin-dialogs.service';
import {
    ACME_NEW_KEY,
    buildMarketListedKey,
    buildMarketProposedKey,
    buildMarketSource,
    buildMarketSourceSync,
} from '../../testing/plugin-fixtures';
import { PLUGIN_ERROR_MESSAGES } from '../../utils/plugin-error-message.util';
import { MarketSourcesPageComponent } from './market-sources-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const SOURCES_URL = '/api/admin/plugin-market-sources/';
/** Mid-morning in the browser's own time zone, so the date shown is the same in every zone. */
const NOV_18 = new Date(2026, 10, 18, 10, 0).toISOString();
const NOV_20 = new Date(2026, 10, 20, 10, 0).toISOString();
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
    let openMarketReadToken: Mock<(data: MarketReadTokenDialogData) => Observable<MarketSource | undefined>>;
    let openMarketCaCertificates: Mock<(data: MarketCaCertificatesDialogData) => Observable<MarketSource | undefined>>;
    let openConfirmMarketKey: Mock<
        (data: MarketKeyConfirmDialogData) => Observable<MarketKeyConfirmDialogResult | undefined>
    >;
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
        openMarketReadToken = vi.fn(() => of<MarketSource | undefined>(undefined));
        openMarketCaCertificates = vi.fn(() => of<MarketSource | undefined>(undefined));
        openConfirmMarketKey = vi.fn(() => of<MarketKeyConfirmDialogResult | undefined>(undefined));
        toast = { success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() };
        TestBed.configureTestingModule({
            imports: [MarketSourcesPageComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                {
                    provide: PluginDialogsService,
                    useValue: {
                        openAddMarketSource,
                        openMarketReadToken,
                        openConfirmMarketKey,
                        openMarketCaCertificates,
                    },
                },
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

    describe('beta versions', () => {
        const OFFERING_BETA = buildMarketSource({ ...SYNCED, include_beta: true });

        function betaSwitch(name: string): HTMLInputElement {
            return row(name)!.querySelector<HTMLInputElement>('.sources__beta input[type="checkbox"]')!;
        }

        function toggleBeta(name: string): void {
            betaSwitch(name).click();
            fixture.detectChanges();
        }

        function expectPatch(sourceId: number): ReturnType<HttpTestingController['expectOne']> {
            return http.expectOne({ url: `${SOURCES_URL}${sourceId}/`, method: 'PATCH' });
        }

        it('shows per source whether it offers beta versions, the switch named by its row', () => {
            render([NEVER_SYNCED, OFFERING_BETA]);

            expect(betaSwitch('Acme market').checked).toBe(false);
            expect(betaSwitch('Beacon market').checked).toBe(true);
            expect(betaSwitch('Acme market').getAttribute('aria-label')).toBe('Offer beta versions from Acme market');
            expect(text(row('Acme market')!.querySelector('.sources__beta'))).toBe('Offer beta versions');
        });

        it('says what offering beta versions does, and that automatic updates stay stable, then saves it', () => {
            render([NEVER_SYNCED]);

            toggleBeta('Acme market');

            const question = confirm.mock.calls[0][0];
            expect(question.message).toBe(
                'The Store then shows the beta versions of <strong>Acme market</strong> too, marked Beta, and a ' +
                    'SuperAdmin may install one or update a plugin to one. Automatic updates still install only ' +
                    'stable versions.'
            );
            const patch = expectPatch(4);
            expect(patch.request.body).toEqual({ include_beta: true });
            patch.flush({ ...NEVER_SYNCED, include_beta: true });
            fixture.detectChanges();

            expect(betaSwitch('Acme market').checked).toBe(true);
            expect(toast.success).toHaveBeenCalledWith(
                'The Store now shows the beta versions of Acme market. Automatic updates still install only stable ones.'
            );
        });

        it.each<ConfirmationResult>([false, 'close'])(
            'keeps beta versions off when offering them is not confirmed (%s)',
            (answer) => {
                const answers = new Subject<ConfirmationResult>();
                confirm.mockReturnValue(answers);
                render([NEVER_SYNCED]);

                toggleBeta('Acme market');
                expect(betaSwitch('Acme market').checked).toBe(true);
                answers.next(answer);
                answers.complete();
                fixture.detectChanges();

                expect(betaSwitch('Acme market').checked).toBe(false);
                // afterEach: no PATCH was sent.
            }
        );

        it('stops offering beta versions at once, without asking, and says what is installed stays', () => {
            render([OFFERING_BETA]);

            toggleBeta('Beacon market');

            expect(confirm).not.toHaveBeenCalled();
            const patch = expectPatch(5);
            expect(patch.request.body).toEqual({ include_beta: false });
            patch.flush({ ...OFFERING_BETA, include_beta: false });
            fixture.detectChanges();

            expect(betaSwitch('Beacon market').checked).toBe(false);
            expect(toast.success).toHaveBeenCalledWith(
                'The Store no longer shows the beta versions of Beacon market. Beta versions already installed keep ' +
                    'running, and a later stable version is offered as their update.'
            );
        });

        it('waits while the change is saved, and goes back to what the source has when it is refused', () => {
            render([NEVER_SYNCED]);

            toggleBeta('Acme market');
            const patch = expectPatch(4);
            expect(betaSwitch('Acme market').disabled).toBe(true);

            patch.flush(
                { status_code: 404, code: 'market_source_not_found', message: 'Not found.' },
                { status: 404, statusText: 'Not Found' }
            );
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([NEVER_SYNCED]);
            fixture.detectChanges();

            expect(toast.error).toHaveBeenCalledWith(PLUGIN_ERROR_MESSAGES.market_source_not_found);
            expect(betaSwitch('Acme market').checked).toBe(false);
            expect(betaSwitch('Acme market').disabled).toBe(false);
        });

        it('names the source in the question as text, never as markup', () => {
            render([buildMarketSource({ name: '<img src=x onerror=alert(1)>' })]);

            toggleBeta('<img src=x onerror=alert(1)>');
            expectPatch(4).flush(buildMarketSource({ include_beta: true }));

            expect(confirm.mock.calls[0][0].message).toContain('<strong>&lt;img src=x onerror=alert(1)&gt;</strong>');
        });
    });

    describe('read token', () => {
        const PRIVATE_WITH_TOKEN = buildMarketSource({
            access: 'token',
            read_token: { configured: true, tail: 'x9Qa', set_at: NOV_18 },
        });
        const PRIVATE_WITHOUT_TOKEN = buildMarketSource({ access: 'token' });

        function accessCell(name: string): HTMLElement {
            // The row's cells follow the columns; the access cell holds the token line.
            return row(name)!.querySelector<HTMLElement>('.sources__token')!.closest<HTMLElement>('.sources__stack')!;
        }

        function buttonsIn(container: HTMLElement): string[] {
            return Array.from(container.querySelectorAll('button')).map((candidate) => text(candidate));
        }

        function answerNextRead(sources: MarketSource[]): void {
            vi.advanceTimersByTime(3_000);
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush(sources);
            fixture.detectChanges();
        }

        it('badges a private market and names its token only by its last 4 characters and when it was set', () => {
            render([PRIVATE_WITH_TOKEN]);

            const cell = accessCell('Acme market');
            expect(Array.from(cell.querySelectorAll('app-plugin-badge')).map((badge) => text(badge))).toEqual([
                'Private',
            ]);
            expect(text(cell.querySelector('.sources__token'))).toBe('Read token set · ends with …x9Qa · Nov 18, 2026');
            expect(buttonsIn(cell)).toEqual(['Replace token', 'Remove token']);
        });

        it.each<[string, MarketSource, boolean]>([
            ['a public market', NEVER_SYNCED, false],
            // A private market cannot sync without one: the line says it in the warning colour.
            ['a private market', PRIVATE_WITHOUT_TOKEN, true],
        ])('says %s has no read token, and offers to add one', (_case, source, warns) => {
            render([source]);

            const cell = accessCell('Acme market');
            expect(text(cell.querySelector('.sources__token'))).toBe('No read token');
            expect(cell.querySelector('.sources__token--missing') !== null).toBe(warns);
            expect(buttonsIn(cell)).toEqual(['Add token']);
        });

        it('saves a token through its dialog, then follows the sync it queued to its end', () => {
            vi.useFakeTimers();
            const saved = buildMarketSource({
                ...PRIVATE_WITH_TOKEN,
                read_token: { configured: true, tail: '1706', set_at: NOV_20 },
                sync: buildMarketSourceSync({ activity: 'queued' }),
            });
            openMarketReadToken.mockReturnValue(of(saved));
            render([PRIVATE_WITH_TOKEN]);

            clickInRow('Acme market', 'Replace token');

            expect(openMarketReadToken).toHaveBeenCalledExactlyOnceWith({ source: PRIVATE_WITH_TOKEN });
            expect(text(accessCell('Acme market').querySelector('.sources__token'))).toBe(
                'Read token set · ends with …1706 · Nov 20, 2026'
            );
            expect(badges('Acme market')).toContain('Waiting to sync');
            expect(toast.success).toHaveBeenCalledWith('The read token of Acme market is saved. Syncing now.');

            answerNextRead([
                { ...saved, sync: buildMarketSourceSync({ status: 'ok', last_attempt_at: '2026-11-20T10:01:00Z' }) },
            ]);

            expect(toast.success).toHaveBeenLastCalledWith('Acme market is synced: 0 plugins listed.');
        });

        it('keeps the source as it was when the token dialog is closed without saving', () => {
            render([PRIVATE_WITHOUT_TOKEN]);

            clickInRow('Acme market', 'Add token');

            expect(openMarketReadToken).toHaveBeenCalledExactlyOnceWith({ source: PRIVATE_WITHOUT_TOKEN });
            expect(text(accessCell('Acme market').querySelector('.sources__token'))).toBe('No read token');
            expect(toast.success).not.toHaveBeenCalled();
        });

        it('removes the token once confirmed, then follows the sync it queued to its end', () => {
            vi.useFakeTimers();
            render([PRIVATE_WITH_TOKEN]);

            clickInRow('Acme market', 'Remove token');

            const question = confirm.mock.calls[0][0];
            expect(question.message).toContain('<strong>Acme market</strong>');
            expect(question.caution).toBe(
                'This market is private: its syncs and installs from it fail until you add a token again.'
            );
            expect(question.confirmText).toBe('Remove token');
            const removal = http.expectOne(`${SOURCES_URL}4/read-token/`);
            expect(removal.request.method).toBe('DELETE');
            removal.flush(
                buildMarketSource({ ...PRIVATE_WITHOUT_TOKEN, sync: buildMarketSourceSync({ activity: 'queued' }) })
            );
            fixture.detectChanges();

            expect(text(accessCell('Acme market').querySelector('.sources__token'))).toBe('No read token');
            expect(toast.success).toHaveBeenCalledWith('The read token of Acme market is removed. Syncing now.');

            answerNextRead([
                buildMarketSource({
                    ...PRIVATE_WITHOUT_TOKEN,
                    sync: buildMarketSourceSync({
                        status: 'failing',
                        last_attempt_at: '2026-11-20T10:01:00Z',
                        error_code: 'market_access_denied',
                        error_message:
                            'https://market.acme.example/market.json answered HTTP 401: this market is private and ' +
                            'needs a read token.',
                    }),
                }),
            ]);

            expect(toast.warning).toHaveBeenCalledExactlyOnceWith(
                "Couldn't sync Acme market: https://market.acme.example/market.json answered HTTP 401: this market " +
                    'is private and needs a read token.'
            );
        });

        it('warns of nothing more when removing the token of a public market', () => {
            render([buildMarketSource({ read_token: PRIVATE_WITH_TOKEN.read_token })]);

            clickInRow('Acme market', 'Remove token');
            http.expectOne(`${SOURCES_URL}4/read-token/`).flush(NEVER_SYNCED);

            expect(confirm.mock.calls[0][0].caution).toBeUndefined();
        });

        it.each<ConfirmationResult>([false, 'close'])(
            'keeps the token when the removal is not confirmed (%s)',
            (answer) => {
                confirm.mockReturnValue(of(answer));
                render([PRIVATE_WITH_TOKEN]);

                clickInRow('Acme market', 'Remove token');

                expect(buttonsIn(accessCell('Acme market'))).toEqual(['Replace token', 'Remove token']);
                // afterEach: no DELETE was sent.
            }
        );

        it('says why the token could not be removed, and shows the list as it is now', () => {
            render([PRIVATE_WITH_TOKEN, SYNCED]);

            clickInRow('Acme market', 'Remove token');
            http.expectOne(`${SOURCES_URL}4/read-token/`).flush(
                { status_code: 404, code: 'market_source_not_found', message: 'Not found.' },
                { status: 404, statusText: 'Not Found' }
            );
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([SYNCED]);
            fixture.detectChanges();

            expect(toast.error).toHaveBeenCalledWith(PLUGIN_ERROR_MESSAGES.market_source_not_found);
            expect(rowNames()).toEqual(['Beacon market']);
        });

        it('names the source in the removal question as text, never as markup', () => {
            render([buildMarketSource({ ...PRIVATE_WITH_TOKEN, name: '<img src=x onerror=alert(1)>' })]);

            clickInRow('<img src=x onerror=alert(1)>', 'Remove token');
            http.expectOne(`${SOURCES_URL}4/read-token/`).flush(NEVER_SYNCED);

            expect(confirm.mock.calls[0][0].message).toContain('<strong>&lt;img src=x onerror=alert(1)&gt;</strong>');
        });
    });

    describe('market keys', () => {
        const PROPOSED = buildMarketProposedKey();
        const PROPOSING = buildMarketSource({
            pinned_keys: [{ ...NEVER_SYNCED.pinned_keys[0], market_status: 'retiring' }],
            proposed_keys: [PROPOSED],
        });

        function banners(): HTMLElement[] {
            return Array.from(element.querySelectorAll<HTMLElement>('app-market-key-proposal-banner'));
        }

        function clickInBanner(banner: HTMLElement, label: string): void {
            Array.from(banner.querySelectorAll<HTMLButtonElement>('button'))
                .find((candidate) => text(candidate) === label)!
                .click();
            fixture.detectChanges();
        }

        /** What the banner's key list shows under a label (Key id, Fingerprint). */
        function keyFact(banner: HTMLElement, label: string): string {
            const term = Array.from(banner.querySelectorAll('dt')).find((candidate) => text(candidate) === label);
            return text(term?.nextElementSibling);
        }

        function fixButton(name: string): HTMLButtonElement | null {
            return row(name)!.querySelector<HTMLButtonElement>('.sources__fix button');
        }

        it("shows each source's trusted keys by fingerprint, and badges one the market is retiring", () => {
            render([SYNCED, PROPOSING]);

            const beaconKey = row('Beacon market')!.querySelector('.sources__key')!;
            expect(text(beaconKey.querySelector('.sources__key-fingerprint'))).toBe(
                'SHA256:47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU'
            );
            expect(beaconKey.querySelector('app-plugin-badge')).toBeNull();
            const acmeKey = row('Acme market')!.querySelector('.sources__key')!;
            expect(text(acmeKey.querySelector('.sources__key-fingerprint'))).toBe(
                'SHA256:47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU'
            );
            expect(text(acmeKey.querySelector('app-plugin-badge'))).toBe('Retiring');
        });

        it('shows a notice per proposed key: the market, the key in full, who endorsed it and when to confirm it', () => {
            render([SYNCED, PROPOSING]);

            expect(banners()).toHaveLength(1);
            const banner = banners()[0];
            expect(text(banner.querySelector('.proposal__title'))).toBe('New key for Acme market');
            expect(text(banner)).toContain(
                'The market announced a new signing key on Nov 19, 2026. It is endorsed by key A1B2C3D4E5F60718, ' +
                    'which this source trusts now.'
            );
            expect(text(banner)).toContain(`Endorsing key fingerprint ${buildMarketListedKey().fingerprint}`);
            expect(keyFact(banner, 'Key id')).toBe(ACME_NEW_KEY.key_id);
            expect(keyFact(banner, 'Fingerprint')).toBe(ACME_NEW_KEY.fingerprint);
            expect(text(banner)).toContain(
                "Confirm only if the market's operator gave you this fingerprint through another channel than the market."
            );
        });

        it('shows no notice while no market proposes a key', () => {
            render([NEVER_SYNCED, SYNCED]);

            expect(banners()).toHaveLength(0);
        });

        it('confirms a proposed key through its dialog, then follows the sync it queued to its end', () => {
            vi.useFakeTimers();
            const confirmed = buildMarketSource({
                pinned_keys: [
                    PROPOSING.pinned_keys[0],
                    {
                        key_id: ACME_NEW_KEY.key_id,
                        fingerprint: ACME_NEW_KEY.fingerprint,
                        pinned_at: '2026-11-20T10:00:00Z',
                        market_status: 'active',
                    },
                ],
                sync: buildMarketSourceSync({ activity: 'queued' }),
            });
            openConfirmMarketKey.mockReturnValue(of({ outcome: 'confirmed', source: confirmed }));
            render([PROPOSING]);

            clickInBanner(banners()[0], 'Confirm new key…');

            expect(openConfirmMarketKey).toHaveBeenCalledExactlyOnceWith({ source: PROPOSING, key: PROPOSED });
            expect(banners()).toHaveLength(0);
            expect(row('Acme market')!.querySelectorAll('.sources__key')).toHaveLength(2);
            expect(toast.success).toHaveBeenCalledWith(
                'Key 0F1E2D3C4B5A6978 of Acme market is confirmed. Syncing now.'
            );

            vi.advanceTimersByTime(3_000);
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([
                {
                    ...confirmed,
                    sync: buildMarketSourceSync({ status: 'ok', last_attempt_at: '2026-11-20T10:01:00Z' }),
                },
            ]);
            fixture.detectChanges();

            expect(toast.success).toHaveBeenLastCalledWith('Acme market is synced: 0 plugins listed.');
        });

        it('keeps the notice when the confirmation is cancelled', () => {
            render([PROPOSING]);

            clickInBanner(banners()[0], 'Confirm new key…');

            expect(banners()).toHaveLength(1);
            expect(toast.success).not.toHaveBeenCalled();
        });

        it('reads the list again when the market no longer proposes the key', () => {
            openConfirmMarketKey.mockReturnValue(of({ outcome: 'stale' }));
            render([PROPOSING]);

            clickInBanner(banners()[0], 'Confirm new key…');
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([NEVER_SYNCED]);
            fixture.detectChanges();

            expect(banners()).toHaveLength(0);
        });

        it.each<[string, MarketSource, string, string | null]>([
            [
                'refused its read token',
                buildMarketSource({
                    access: 'token',
                    read_token: { configured: true, tail: 'x9Qa', set_at: NOV_18 },
                    sync: buildMarketSourceSync({ status: 'failing', error_code: 'market_access_denied' }),
                }),
                'Replace token',
                'token',
            ],
            [
                'signs with a key waiting for confirmation',
                buildMarketSource({
                    ...PROPOSING,
                    sync: buildMarketSourceSync({ status: 'failing', error_code: 'market_key_unconfirmed' }),
                }),
                'Confirm new key…',
                'key',
            ],
        ])('offers the fix next to the reason when the market %s', (_case, source, label, opens) => {
            render([source]);

            const fix = fixButton('Acme market')!;
            expect(text(fix)).toBe(label);
            fix.click();
            fixture.detectChanges();

            if (opens === 'token') expect(openMarketReadToken).toHaveBeenCalledExactlyOnceWith({ source });
            else expect(openConfirmMarketKey).toHaveBeenCalledExactlyOnceWith({ source, key: PROPOSED });
        });

        it.each<[string, MarketSource]>([
            [
                'a key waiting for confirmation it no longer proposes',
                buildMarketSource({
                    sync: buildMarketSourceSync({ status: 'failing', error_code: 'market_key_unconfirmed' }),
                }),
            ],
            // Its Access cell already offers Add token, beside "No read token".
            [
                'access denied and no token',
                buildMarketSource({
                    access: 'token',
                    sync: buildMarketSourceSync({ status: 'failing', error_code: 'market_access_denied' }),
                }),
            ],
            ['another reason', FAILING],
            ['nothing, though it proposes a key', PROPOSING],
        ])('offers no fix next to a source failing with %s', (_case, source) => {
            render([source]);

            expect(fixButton(source.name)).toBeNull();
        });

        it.each<[string, string | null, string]>([
            [
                'names the second proposal by key id',
                'index.json is signed with key 1122334455667788, which waits.',
                '1122334455667788',
            ],
            [
                'names the second proposal by fingerprint',
                'index.json is signed with SHA256:Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0Fe9Dc8Ba7Zy6.',
                '1122334455667788',
            ],
            ['names no proposal', 'index.json is signed with a key that waits for confirmation.', ACME_NEW_KEY.key_id],
            ['has no detail', null, ACME_NEW_KEY.key_id],
        ])('confirms, from a failing row, the key its stored failure %s', (_case, detail, expectedKeyId) => {
            const second = buildMarketProposedKey({
                key_id: '1122334455667788',
                public_key: 'RWSIdmVUQzIhEP/u3cy7qpmId2ZVRDMiEQDv3sy7qpmIdw==',
                fingerprint: 'SHA256:Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0Fe9Dc8Ba7Zy6',
            });
            const source = buildMarketSource({
                proposed_keys: [PROPOSED, second],
                sync: buildMarketSourceSync({
                    status: 'failing',
                    error_code: 'market_key_unconfirmed',
                    error_message: detail,
                }),
            });
            render([source]);

            fixButton('Acme market')!.click();
            fixture.detectChanges();

            expect(openConfirmMarketKey.mock.calls[0][0].key.key_id).toBe(expectedKeyId);
        });

        it('names each token and key action starting with the label it shows', () => {
            render([
                buildMarketSource({
                    read_token: { configured: true, tail: 'x9Qa', set_at: NOV_18 },
                    proposed_keys: [PROPOSED],
                    sync: buildMarketSourceSync({ status: 'failing', error_code: 'market_key_unconfirmed' }),
                }),
                buildMarketSource({ ...SYNCED }),
            ]);

            const names = (name: string) =>
                Array.from(row(name)!.querySelectorAll('app-button button'))
                    .map((candidate) => [text(candidate), candidate.getAttribute('aria-label')])
                    // The Network column's actions are named in its own tests.
                    .filter(([label]) => !['Sync now', 'Remove', 'Mark internal'].includes(label!));
            expect(names('Acme market')).toEqual([
                ['Replace token', 'Replace token for Acme market'],
                ['Remove token', 'Remove token for Acme market'],
                ['Confirm new key…', 'Confirm new key for Acme market'],
            ]);
            expect(names('Beacon market')).toEqual([['Add token', 'Add token for Beacon market']]);
            const bannerButton = banners()[0].querySelector('button')!;
            expect(text(bannerButton)).toBe('Confirm new key…');
            expect(bannerButton.getAttribute('aria-label')).toBe('Confirm new key for Acme market');
        });

        it.each([
            [
                'market_access_denied',
                "The market refused EpicStaff's request: it is private and needs a valid read token. Enter the " +
                    "market's read token, or replace the one the source has.",
            ],
            [
                'market_key_unconfirmed',
                'The market now signs with a new key that you have not confirmed, so EpicStaff refused its files and ' +
                    'kept the last good listing. Confirm the new key on the Sources page only if its operator gave you ' +
                    'its fingerprint.',
            ],
        ] as const)('says why a source fails with %s when the server stored no detail', (code, expected) => {
            render([buildMarketSource({ sync: buildMarketSourceSync({ status: 'failing', error_code: code }) })]);

            expect(text(row('Acme market')!.querySelector('.sources__failure'))).toBe(expected);
        });

        it("shows the market's name and keys in the notice as text, never as markup", () => {
            const markup = '<img src=x onerror=alert(1)>';
            render([
                buildMarketSource({
                    name: markup,
                    proposed_keys: [buildMarketProposedKey({ key_id: markup, fingerprint: markup })],
                }),
            ]);

            expect(text(banners()[0].querySelector('.proposal__title'))).toBe(`New key for ${markup}`);
            expect(keyFact(banners()[0], 'Key id')).toBe(markup);
            expect(keyFact(banners()[0], 'Fingerprint')).toBe(markup);
            expect(element.querySelector('app-market-key-proposal-banner img')).toBeNull();
        });
    });

    describe('internal network', () => {
        /** 25 November 2026, noon in the browser's own time zone. */
        const NOW = new Date(2026, 10, 25, 12, 0);
        const DAY_MS = 24 * 60 * 60_000;
        const CORP_ROOT: MarketCaCertificate = {
            fingerprint_sha256: '3f2a9c1d' + '0'.repeat(48) + '77b0e412',
            subject: 'CN=Corp Root CA,O=Corp',
            expires_at: new Date(2028, 0, 15, 12, 0).toISOString(),
        };
        const CORP_ISSUING: MarketCaCertificate = {
            fingerprint_sha256: 'b2'.repeat(32),
            subject: 'CN=Corp Issuing CA,O=Corp',
            expires_at: new Date(NOW.getTime() + 12 * DAY_MS).toISOString(),
        };
        const CORP_OLD: MarketCaCertificate = {
            fingerprint_sha256: 'c3'.repeat(32),
            subject: 'CN=Corp Old CA,O=Corp',
            expires_at: new Date(2026, 10, 1, 12, 0).toISOString(),
        };
        const INTERNAL = buildMarketSource({ internal_network: true });
        const INTERNAL_WITH_CERTIFICATES = buildMarketSource({
            internal_network: true,
            internal_ca_certificates: [CORP_ROOT, CORP_ISSUING, CORP_OLD],
        });
        const SWITCH_OFF_MESSAGE =
            'Markets on the internal network are turned off on this server: the server administrator must set ' +
            'PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED (and PLUGINS_MARKET_INTERNAL_NETWORKS).';

        function networkCell(name: string): HTMLElement {
            return row(name)!.querySelector<HTMLElement>('.sources__network')!;
        }

        function networkButtons(name: string): string[][] {
            return Array.from(networkCell(name).querySelectorAll('app-button button')).map((candidate) => [
                text(candidate),
                candidate.getAttribute('aria-label')!,
            ]);
        }

        /** Each certificate as its line shows it: subject, fingerprint and expiry. */
        function certificateLines(name: string): string[][] {
            return Array.from(networkCell(name).querySelectorAll('li')).map((item) =>
                Array.from(item.children).map((part) => text(part))
            );
        }

        function queued(source: MarketSource): MarketSource {
            return { ...source, sync: buildMarketSourceSync({ activity: 'queued' }) };
        }

        beforeEach(() => {
            vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval', 'setTimeout', 'clearTimeout'] });
            vi.setSystemTime(NOW);
        });

        it('says a source is on the public internet, and offers to mark it', () => {
            render([NEVER_SYNCED]);

            expect(text(networkCell('Acme market'))).toBe('Public internet Mark internal');
            expect(networkButtons('Acme market')).toEqual([['Mark internal', 'Mark internal for Acme market']]);
        });

        it('says a source on the internal network has no certificates of its own', () => {
            render([INTERNAL]);

            expect(badges('Acme market')).toContain('Internal network');
            expect(text(networkCell('Acme market'))).toContain('No CA certificates of its own');
            expect(networkButtons('Acme market')).toEqual([
                ['Add certificates', 'Add certificates for Acme market'],
                ['Unmark internal', 'Unmark internal for Acme market'],
            ]);
        });

        it('lists the certificates by subject, short fingerprint and expiry, saying when one is near or past its end', () => {
            render([INTERNAL_WITH_CERTIFICATES]);

            expect(certificateLines('Acme market')).toEqual([
                ['CN=Corp Root CA,O=Corp', 'SHA-256 3f2a9c1d…77b0e412', 'Expires on Jan 15, 2028'],
                ['CN=Corp Issuing CA,O=Corp', 'SHA-256 b2b2b2b2…b2b2b2b2', 'Expires in 12 days, on Dec 7, 2026'],
                ['CN=Corp Old CA,O=Corp', 'SHA-256 c3c3c3c3…c3c3c3c3', 'Expired on Nov 1, 2026'],
            ]);
            expect(networkButtons('Acme market').map(([label]) => label)).toEqual([
                'Replace certificates',
                'Remove certificates',
                'Unmark internal',
            ]);
        });

        it('copies the whole fingerprint of a certificate', () => {
            const writeText = vi.fn(() => Promise.resolve());
            vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
            render([buildMarketSource({ internal_network: true, internal_ca_certificates: [CORP_ROOT] })]);

            const copy = networkCell('Acme market').querySelector<HTMLButtonElement>('app-copy-button button')!;
            expect(copy.getAttribute('aria-label')).toBe('Copy the SHA-256 fingerprint of CN=Corp Root CA,O=Corp');
            copy.click();

            expect(writeText).toHaveBeenCalledExactlyOnceWith(CORP_ROOT.fingerprint_sha256);
        });

        it('turns the expiry warning on as the day nears, without a new read', () => {
            const in31Days = { ...CORP_ROOT, expires_at: new Date(NOW.getTime() + 31 * DAY_MS).toISOString() };
            render([buildMarketSource({ internal_network: true, internal_ca_certificates: [in31Days] })]);
            expect(certificateLines('Acme market')[0][2]).toBe('Expires on Dec 26, 2026');

            vi.advanceTimersByTime(2 * DAY_MS);
            fixture.detectChanges();

            expect(certificateLines('Acme market')[0][2]).toBe('Expires in 29 days, on Dec 26, 2026');
        });

        it('marks a source once confirmed, then follows the sync it queued', () => {
            render([NEVER_SYNCED]);

            clickInRow('Acme market', 'Mark internal');

            const question = confirm.mock.calls[0][0];
            expect(question.message).toContain('<strong>Acme market</strong>');
            expect(question.message).toContain('Do this only for a market that runs there.');
            expect(question.caution).toContain('The server administrator must allow markets on the internal network');
            expect(question.confirmText).toBe('Mark internal');
            const update = http.expectOne(`${SOURCES_URL}4/`);
            expect(update.request.method).toBe('PATCH');
            expect(update.request.body).toEqual({ internal_network: true });
            update.flush(queued(INTERNAL));
            fixture.detectChanges();

            expect(badges('Acme market')).toEqual(expect.arrayContaining(['Internal network', 'Waiting to sync']));
            expect(toast.success).toHaveBeenCalledWith(
                'Acme market is marked as on the internal network. Syncing now.'
            );

            vi.advanceTimersByTime(3_000);
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([
                { ...INTERNAL, sync: buildMarketSourceSync({ status: 'ok', last_attempt_at: NOW.toISOString() }) },
            ]);
            fixture.detectChanges();
            expect(toast.success).toHaveBeenLastCalledWith('Acme market is synced: 0 plugins listed.');
        });

        it("says in the server's words that it does not allow the mark, and shows the list as it is now", () => {
            render([NEVER_SYNCED]);

            clickInRow('Acme market', 'Mark internal');
            http.expectOne(`${SOURCES_URL}4/`).flush(
                { status_code: 400, code: 'market_internal_network_disabled', message: SWITCH_OFF_MESSAGE },
                { status: 400, statusText: 'Bad Request' }
            );
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([NEVER_SYNCED]);
            fixture.detectChanges();

            expect(toast.error).toHaveBeenCalledExactlyOnceWith(SWITCH_OFF_MESSAGE);
            expect(text(networkCell('Acme market'))).toContain('Public internet');
        });

        it.each<[string, MarketSource, string | undefined]>([
            [
                'with certificates, saying they go too',
                INTERNAL_WITH_CERTIFICATES,
                'Its CA certificates are removed too.',
            ],
            ['without certificates', INTERNAL, undefined],
        ])('unmarks a source %s once confirmed', (_case, source, caution) => {
            render([source]);

            clickInRow('Acme market', 'Unmark internal');

            expect(confirm.mock.calls[0][0].caution).toBe(caution);
            const update = http.expectOne(`${SOURCES_URL}4/`);
            expect(update.request.method).toBe('PATCH');
            expect(update.request.body).toEqual({ internal_network: false });
            update.flush(queued(NEVER_SYNCED));
            fixture.detectChanges();

            expect(text(networkCell('Acme market'))).toBe('Public internet Mark internal');
            expect(toast.success).toHaveBeenCalledWith(
                'Acme market is no longer marked as on the internal network. Syncing now.'
            );
        });

        it('removes the certificates once confirmed, keeping the mark', () => {
            render([INTERNAL_WITH_CERTIFICATES]);

            clickInRow('Acme market', 'Remove certificates');

            expect(confirm.mock.calls[0][0].confirmText).toBe('Remove certificates');
            const update = http.expectOne(`${SOURCES_URL}4/`);
            expect(update.request.method).toBe('PATCH');
            expect(update.request.body).toEqual({ internal_ca_certificates: null });
            update.flush(queued(INTERNAL));
            fixture.detectChanges();

            expect(certificateLines('Acme market')).toEqual([]);
            expect(text(networkCell('Acme market'))).toContain('No CA certificates of its own');
            expect(toast.success).toHaveBeenCalledWith('The CA certificates of Acme market are removed. Syncing now.');
        });

        it.each<[string, ConfirmationResult]>([
            ['Mark internal', false],
            ['Unmark internal', 'close'],
            ['Remove certificates', false],
        ])('changes nothing when %s is not confirmed (%s)', (action, answer) => {
            confirm.mockReturnValue(of(answer));
            const source = action === 'Mark internal' ? NEVER_SYNCED : INTERNAL_WITH_CERTIFICATES;
            render([source]);

            clickInRow('Acme market', action);

            expect(toast.success).not.toHaveBeenCalled();
            // afterEach: no PATCH was sent.
        });

        it('adds or replaces the certificates through their dialog, then follows the sync it queued', () => {
            const saved = queued({ ...INTERNAL, internal_ca_certificates: [CORP_ROOT] });
            openMarketCaCertificates.mockReturnValue(of(saved));
            render([INTERNAL]);

            clickInRow('Acme market', 'Add certificates');

            expect(openMarketCaCertificates).toHaveBeenCalledExactlyOnceWith({ source: INTERNAL });
            expect(certificateLines('Acme market').map(([subject]) => subject)).toEqual(['CN=Corp Root CA,O=Corp']);
            expect(badges('Acme market')).toContain('Waiting to sync');
            expect(toast.success).toHaveBeenCalledWith('The CA certificates of Acme market are saved. Syncing now.');
            vi.advanceTimersByTime(3_000);
            http.expectOne({ url: SOURCES_URL, method: 'GET' }).flush([saved]);
        });

        it.each<[string, string | null, string]>([
            ['market_internal_network_disabled', SWITCH_OFF_MESSAGE, SWITCH_OFF_MESSAGE],
            [
                'market_internal_network_disabled',
                null,
                'This EpicStaff does not allow markets on the internal network. The server administrator must ' +
                    'enable PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED first.',
            ],
            [
                'market_unreachable',
                'market.corp.example resolves to 10.0.4.7, which is not a public internet address. If this market ' +
                    'is on your internal network, mark the source as such',
                'market.corp.example resolves to 10.0.4.7, which is not a public internet address. If this market ' +
                    'is on your internal network, mark the source as such',
            ],
        ])('says why a source fails with %s (stored detail: %s)', (code, detail, expected) => {
            render([
                buildMarketSource({
                    sync: buildMarketSourceSync({
                        status: 'failing',
                        error_code: code as MarketSourceSync['error_code'],
                        error_message: detail,
                    }),
                }),
            ]);

            expect(text(row('Acme market')!.querySelector('.sources__failure'))).toBe(expected);
        });

        it.each<[string, boolean]>([
            ['Mark internal', false],
            ['Unmark internal', true],
            ['Remove certificates', true],
        ])('names the source in the %s question as text, never as markup', (action, internal) => {
            const name = '<img src=x onerror=alert(1)>';
            const source = internal ? INTERNAL_WITH_CERTIFICATES : NEVER_SYNCED;
            render([buildMarketSource({ ...source, name })]);

            clickInRow(name, action);
            http.expectOne(`${SOURCES_URL}4/`).flush(source);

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
