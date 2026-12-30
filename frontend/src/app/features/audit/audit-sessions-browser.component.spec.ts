import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { GeneralPreferences, GetMeResponse, ListPreferences } from '@shared/models';
import { APP_STORAGE, AppStorageService } from '@shared/services';
import { of } from 'rxjs';

import { ActiveOrgService } from '../../services/auth/active-org.service';
import { AuthService } from '../../services/auth/auth.service';
import { PermissionsService } from '../../services/auth/permissions.service';
import { ProfileService } from '../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A } from '../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../services/config';
import { ToastMessage, ToastService } from '../../services/notifications';
import { AuditSessionsBrowserComponent } from './audit-sessions-browser.component';
import { EMPTY_AUDIT_FILTER } from './models/audit-filter.models';
import { AuditPreset } from './models/audit-preset.models';
import { AuditSessionEvent } from './models/audit-session.models';
import { AuditFilterStorageService } from './services/audit-filter-storage.service';
import { AuditTokenService } from './services/audit-token.service';
import { auditFilterStorageKey, writeStoredAuditFilter } from './utils/audit-filter-storage.util';

const ORG_ID = 1;
const ALICE_ID = 7;
const BOB_ID = 8;
const SEARCH_URL = '/auditor/api/audit/sessions/search';
// the page applies typed text after this pause
const SEARCH_DEBOUNCE_MS = 400;

// The filter controls measure themselves with ResizeObserver, which jsdom lacks.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function signIn(userId: number): void {
    TestBed.inject(ProfileService).getCurrentUser().subscribe();
    TestBed.inject(HttpTestingController)
        .expectOne('/api/profile/')
        .flush({ id: userId, is_superadmin: false, memberships: [] } as unknown as GetMeResponse);
}

function openPage(): { fixture: ComponentFixture<AuditSessionsBrowserComponent>; http: HttpTestingController } {
    const fixture = TestBed.createComponent(AuditSessionsBrowserComponent);
    fixture.detectChanges();
    return { fixture, http: TestBed.inject(HttpTestingController) };
}

function searchedText(http: HttpTestingController): unknown {
    const request = http.expectOne(SEARCH_URL);
    request.flush({ items: [], next_cursor: null, partial: false });
    return request.request.body.filters;
}

function textFilter(value: string): unknown {
    return { field: '__text__', op: 'contains', value };
}

function storedAuditFilterKeys(): string[] {
    return Object.keys(localStorage).filter((key) => key.startsWith('epicstaff.audit.filter.'));
}

describe('AuditSessionsBrowserComponent saved filter', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        localStorage.clear();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/', auditorUrl: '/auditor/' } },
                { provide: AuditTokenService, useValue: { getToken: () => of('audit-token') } },
                { provide: ActiveOrgService, useValue: { activeOrgId: () => ORG_ID } },
                { provide: PermissionsService, useValue: { can: () => true, setSuperadmin: () => undefined } },
                { provide: APP_STORAGE, useExisting: AuditFilterStorageService, multi: true },
            ],
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    it("opens with the search the signed-in user saved in this organization, not another user's", () => {
        writeStoredAuditFilter(auditFilterStorageKey(ORG_ID, ALICE_ID, 'applied'), {
            ...EMPTY_AUDIT_FILTER,
            searchText: 'alice text',
        });
        writeStoredAuditFilter(auditFilterStorageKey(ORG_ID, BOB_ID, 'applied'), {
            ...EMPTY_AUDIT_FILTER,
            searchText: 'bob text',
        });
        signIn(BOB_ID);

        const { http } = openPage();

        expect(searchedText(http)).toEqual(textFilter('bob text'));
    });

    it('saves a search typed just before sign-out nowhere, though the page still runs it', () => {
        vi.useFakeTimers();
        signIn(ALICE_ID);
        const { fixture, http } = openPage();
        searchedText(http);

        const search = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            'input[aria-label="Search every field"]'
        )!;
        search.value = 'secret';
        search.dispatchEvent(new Event('input'));
        TestBed.inject(AuthService).logout().subscribe();
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
        fixture.detectChanges();

        expect(searchedText(http)).toEqual(textFilter('secret'));
        expect(storedAuditFilterKeys()).toEqual([]);
    });

    // Stored JSON can hold any value; a wrong-typed field must not leave the page without its table.
    it('still runs a stored search whose flow filter is null', () => {
        localStorage.setItem(
            auditFilterStorageKey(ORG_ID, ALICE_ID, 'applied')!,
            JSON.stringify({ searchText: 'alice text', flow: null })
        );
        signIn(ALICE_ID);

        const { http } = openPage();

        expect(searchedText(http)).toEqual(textFilter('alice text'));
    });

    // An org switch clears every storage, then reloads the signed-in user while this page is still open.
    it('does not save the filter again when an org switch reloads the user', () => {
        writeStoredAuditFilter(auditFilterStorageKey(ORG_ID, ALICE_ID, 'applied'), {
            ...EMPTY_AUDIT_FILTER,
            searchText: 'alice text',
        });
        signIn(ALICE_ID);
        const { fixture, http } = openPage();
        searchedText(http);

        TestBed.inject(AppStorageService).clearAll();
        signIn(ALICE_ID);
        fixture.detectChanges();

        expect(storedAuditFilterKeys()).toEqual([]);
    });
});

describe('AuditSessionsBrowserComponent export', () => {
    const EXPORT_URL = '/auditor/api/audit/sessions/export';
    const SESSION_EVENT: AuditSessionEvent = {
        id: 'session-1',
        parent_id: '',
        session_id: 11,
        session_message_id: null,
        kind: 'session',
        status: 'completed',
        name: 'Billing',
        flow_name: 'Billing',
        node_type: '',
        input: null,
        output: null,
        error: null,
        details: {},
        event_time: '2026-10-30T10:00:00Z',
        record_time: null,
        ord_id: 1,
        filter_matched: true,
    };

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        localStorage.clear();
        // The zone the browser reports while the user chose no display timezone, by the old name Intl may still use.
        vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({
            timeZone: 'Europe/Kiev',
        } as Intl.ResolvedDateTimeFormatOptions);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/', auditorUrl: '/auditor/' } },
                { provide: AuditTokenService, useValue: { getToken: () => of('audit-token') } },
                { provide: ActiveOrgService, useValue: { activeOrgId: () => ORG_ID } },
                { provide: PermissionsService, useValue: { can: () => true, setSuperadmin: () => undefined } },
            ],
        });
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
        localStorage.clear();
    });

    function signInWithDisplayTimezone(displayTimezone: string | null): void {
        const user = memberOf(ORGANIZATION_A);
        const general: GeneralPreferences = {
            display_timezone: displayTimezone,
            chat_send_key: 'enter',
        };
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        TestBed.inject(HttpTestingController)
            .expectOne('/api/profile/')
            .flush({ ...user, preferences: { ...user.preferences, general } });
    }

    it.each([
        { chosen: 'America/New_York', written: 'America/New_York' },
        { chosen: null, written: 'Europe/Kyiv' },
    ])('writes the file in $written while the display timezone is $chosen', ({ chosen, written }) => {
        signInWithDisplayTimezone(chosen);
        const { fixture, http } = openPage();
        http.expectOne(SEARCH_URL).flush({ items: [SESSION_EVENT], next_cursor: null, partial: false });
        fixture.detectChanges();

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('app-action-dropdown-button .adb__main')!
            .click();

        const start = http.expectOne({ method: 'POST', url: EXPORT_URL });
        expect(start.request.body).toEqual(expect.objectContaining({ format: 'json', time_zone: written }));
    });

    it.each([
        {
            failure: "the server's reason",
            status: 429,
            body: {
                type: 'client_error',
                errors: [
                    {
                        code: 'too_many_jobs',
                        detail: 'Too many exports are running; wait for one to finish.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            shown: 'Too many exports are running; wait for one to finish.',
        },
        {
            failure: 'its own message',
            status: 502,
            body: '<html><body>Bad Gateway</body></html>',
            shown: expect.stringMatching(/failed to export/i),
        },
    ])('shows $failure when an export cannot start', ({ status, body, shown }) => {
        signInWithDisplayTimezone(null);
        const { fixture, http } = openPage();
        http.expectOne(SEARCH_URL).flush({ items: [SESSION_EVENT], next_cursor: null, partial: false });
        fixture.detectChanges();
        let toasts: ToastMessage[] = [];
        TestBed.inject(ToastService).toasts$.subscribe((current) => (toasts = current));

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('app-action-dropdown-button .adb__main')!
            .click();
        http.expectOne({ method: 'POST', url: EXPORT_URL }).flush(body, { status, statusText: 'Failed' });

        expect(toasts.map(({ type, message }) => ({ type, message }))).toEqual([{ type: 'error', message: shown }]);
    });
});

describe('AuditSessionsBrowserComponent list preferences', () => {
    const PRESETS_URL = '/api/audit-filter-presets/';
    const DEFAULT_PRESET_ID = 5;
    const billingPreset: AuditPreset = {
        id: DEFAULT_PRESET_ID,
        name: 'Billing',
        filter_body: { ui_state: { version: 1, state: { ...EMPTY_AUDIT_FILTER, searchText: 'billing' } } },
        is_owner: true,
        is_shared: false,
        created_by_name: 'Jane Doe',
        created_at: '2026-10-30T10:00:00Z',
        updated_at: '2026-10-30T10:00:00Z',
    };

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        localStorage.clear();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/', auditorUrl: '/auditor/' } },
                { provide: AuditTokenService, useValue: { getToken: () => of('audit-token') } },
                { provide: ActiveOrgService, useValue: { activeOrgId: () => ORG_ID } },
                { provide: PermissionsService, useValue: { can: () => true, setSuperadmin: () => undefined } },
            ],
        });
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    function signInWithLists(lists: Partial<ListPreferences>): void {
        const user = memberOf(ORGANIZATION_A);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        TestBed.inject(HttpTestingController)
            .expectOne('/api/profile/')
            .flush({ ...user, preferences: { ...user.preferences, lists: { ...user.preferences.lists, ...lists } } });
    }

    function searchRequestBody(http: HttpTestingController): { size: number; filters?: unknown } {
        const request = http.expectOne(SEARCH_URL);
        request.flush({ items: [], next_cursor: null, partial: false });
        return request.request.body;
    }

    function flushPresets(http: HttpTestingController, presets: AuditPreset[]): void {
        http.expectOne((request) => request.url === PRESETS_URL).flush({
            count: presets.length,
            next: null,
            previous: null,
            results: presets,
        });
    }

    it('opens with my page size', () => {
        signInWithLists({ page_size: 50 });

        const { http } = openPage();

        expect(searchRequestBody(http).size).toBe(50);
    });

    it('changes the page size for this visit only, not my preference', () => {
        signInWithLists({ page_size: 50 });
        const { fixture, http } = openPage();
        searchRequestBody(http);

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>('.audit-pager__size button[aria-label="Increase"]')!
            .click();
        fixture.detectChanges();
        expect(searchRequestBody(http).size).toBe(60);

        fixture.destroy();
        openPage();
        expect(searchRequestBody(http).size).toBe(50);
    });

    it('applies my default preset on an empty filter', () => {
        signInWithLists({ audit_sessions_preset_id: { [ORG_ID]: DEFAULT_PRESET_ID } });
        const { http } = openPage();

        flushPresets(http, [billingPreset]);

        expect(searchRequestBody(http).filters).toEqual(textFilter('billing'));
    });

    it('keeps the filter I already have instead of my default preset', () => {
        writeStoredAuditFilter(auditFilterStorageKey(ORG_ID, memberOf(ORGANIZATION_A).id, 'applied'), {
            ...EMPTY_AUDIT_FILTER,
            searchText: 'mine',
        });
        signInWithLists({ audit_sessions_preset_id: { [ORG_ID]: DEFAULT_PRESET_ID } });
        const { http } = openPage();

        http.expectNone((request) => request.url === PRESETS_URL);
        expect(searchRequestBody(http).filters).toEqual(textFilter('mine'));
    });

    it('keeps a search I run while my default preset loads', () => {
        vi.useFakeTimers();
        signInWithLists({ audit_sessions_preset_id: { [ORG_ID]: DEFAULT_PRESET_ID } });
        const { fixture, http } = openPage();

        const search = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            'input[aria-label="Search every field"]'
        )!;
        search.value = 'mine';
        search.dispatchEvent(new Event('input'));
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
        flushPresets(http, [billingPreset]);
        fixture.detectChanges();

        expect(searchRequestBody(http).filters).toEqual(textFilter('mine'));
    });

    it('a deleted default preset is ignored', () => {
        signInWithLists({ audit_sessions_preset_id: { [ORG_ID]: DEFAULT_PRESET_ID } });
        const { http } = openPage();

        flushPresets(http, [{ ...billingPreset, id: DEFAULT_PRESET_ID + 1 }]);

        expect(searchRequestBody(http).filters).toBeUndefined();
    });
});

describe('AuditSessionsBrowserComponent session status', () => {
    const sessionEvent = (
        id: string,
        status: AuditSessionEvent['status'],
        kind: AuditSessionEvent['kind'] = 'session'
    ): AuditSessionEvent => ({
        id,
        parent_id: '',
        session_id: 11,
        session_message_id: null,
        kind,
        status,
        name: 'Billing',
        flow_name: 'Billing',
        node_type: '',
        input: null,
        output: null,
        error: null,
        details: {},
        event_time: '2026-10-30T10:00:00Z',
        record_time: null,
        ord_id: 1,
        filter_matched: true,
    });

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        localStorage.clear();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/', auditorUrl: '/auditor/' } },
                { provide: AuditTokenService, useValue: { getToken: () => of('audit-token') } },
                { provide: ActiveOrgService, useValue: { activeOrgId: () => ORG_ID } },
                { provide: PermissionsService, useValue: { can: () => true, setSuperadmin: () => undefined } },
            ],
        });
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    it('paints each status row by kind and state', () => {
        signIn(ALICE_ID);
        const { fixture, http } = openPage();
        http.expectOne(SEARCH_URL).flush({
            items: [
                sessionEvent('done', 'completed'),
                sessionEvent('broken', 'failed'),
                sessionEvent('live', null),
                // A status from a newer auditor: the row still renders, plain.
                sessionEvent('newer', 'cancelled' as AuditSessionEvent['status']),
                sessionEvent('node-done', 'completed', 'node'),
                sessionEvent('event-done', 'completed', 'event'),
            ],
            next_cursor: null,
            partial: false,
        });
        fixture.detectChanges();

        const table = (fixture.nativeElement as HTMLElement).querySelector('.audit-table')!;
        const statusColumn = Array.from(table.querySelectorAll('thead th')).findIndex(
            (header) => header.textContent?.trim() === 'Status'
        );
        const statuses = Array.from(table.querySelectorAll('tbody tr')).map((row) => {
            const badge = row.querySelectorAll('td')[statusColumn].querySelector('.status-badge')!;
            return [
                badge.querySelector('.status-badge__label')?.textContent?.trim(),
                Array.from(badge.classList).find((name) =>
                    /^status-badge--(accent|success|error|info|neutral)$/.test(name)
                ),
            ];
        });
        expect(statuses).toEqual([
            ['Completed', 'status-badge--success'],
            ['Failed', 'status-badge--error'],
            ['Running', 'status-badge--info'],
            ['Cancelled', 'status-badge--neutral'],
            ['Completed', 'status-badge--accent'],
            ['Completed', 'status-badge--accent'],
        ]);
    });
});
