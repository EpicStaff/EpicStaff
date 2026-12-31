import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, GeneralPreferences, ListPreferences, ResourceCode } from '@shared/models';
import { of } from 'rxjs';

import { ActiveOrgService } from '../../services/auth/active-org.service';
import { PermissionsService } from '../../services/auth/permissions.service';
import { ProfileService } from '../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A, PROFILE_URL } from '../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../services/config';
import { ToastMessage, ToastService } from '../../services/notifications';
import { AuditUserActionsBrowserComponent } from './audit-user-actions-browser.component';
import { EMPTY_AUDIT_FILTER } from './models/audit-filter.models';
import { AuditPreset } from './models/audit-preset.models';
import { AuditUserAction } from './models/audit-user-action.models';
import { AuditTokenService } from './services/audit-token.service';

const SEARCH_URL = '/auditor/api/audit/user_actions/search';
const PRESETS_URL = '/api/audit-filter-presets/';
const FLOWS_URL = '/api/graph-light/';
const MEMBERS_URL = '/api/admin/memberships/';
const TARGET_TYPES_URL = '/auditor/api/audit/user_actions/values/target_type';

const renamedFlow: AuditUserAction = {
    id: 'action-1',
    org_id: 1,
    event_time: '2026-10-30T10:00:00Z',
    record_time: null,
    filter_matched: true,
    number: 41,
    actor_user_id: 3,
    actor_email: 'ann@example.com',
    actor_api_key_name: 'Deploy bot',
    action: 'renamed',
    target_type: 'flow',
    target_id: '4',
    target_name: 'Billing',
    previous_name: 'Invoices v2',
    parent_type: null,
    parent_id: null,
    parent_name: null,
    route: null,
};

const changedRole: AuditUserAction = {
    ...renamedFlow,
    id: 'action-7',
    number: 47,
    actor_api_key_name: null,
    action: 'updated',
    target_type: 'role',
    target_id: '5',
    target_name: 'Support',
    previous_name: null,
    details: ['Flows: View → Edit', 'Flow "Payroll" <b>: no permissions'],
};

/** `lists`: the signed-in user's list preferences, loaded before the page opens; without it no one is signed in. */
function setup(canExport = true, lists: Partial<ListPreferences> | null = null) {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/', auditorUrl: '/auditor/' } },
            { provide: AuditTokenService, useValue: { getToken: () => of('audit-token') } },
            { provide: ActiveOrgService, useValue: { activeOrgId: () => 1 } },
            {
                provide: PermissionsService,
                useValue: {
                    setSuperadmin: () => undefined,
                    can: (resource: ResourceCode, action: ActionCode) =>
                        canExport || !(resource === ResourceCode.UserAudit && action === ActionCode.Export),
                    // what the link to a role checks
                    canInAnyOrg: () => true,
                },
            },
        ],
    });
    if (lists !== null) signInWithLists(lists);
    const fixture = TestBed.createComponent(AuditUserActionsBrowserComponent);
    const http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();
    return { fixture, http, root: fixture.nativeElement as HTMLElement };
}

function flushSearch(http: HttpTestingController, items: AuditUserAction[]): Record<string, unknown> {
    const request = http.expectOne(SEARCH_URL);
    request.flush({ items, next_cursor: null, partial: false });
    return request.request.body;
}

function buttonWithText(root: HTMLElement, text: string): HTMLButtonElement {
    const button = Array.from(root.querySelectorAll('button')).find((item) => item.textContent?.trim() === text);
    if (button === undefined) {
        throw new Error(`No "${text}" button`);
    }
    return button;
}

async function render(fixture: ComponentFixture<AuditUserActionsBrowserComponent>): Promise<void> {
    fixture.detectChanges();
    await fixture.whenStable();
}

function page<T>(results: T[]) {
    return { count: results.length, next: null, previous: null, results };
}

function flushLookups(http: HttpTestingController): void {
    http.expectOne((request) => request.url === FLOWS_URL).flush(
        page([
            { id: 15, name: 'Onboarding' },
            { id: 12, name: 'Billing' },
        ])
    );
    http.expectOne((request) => request.url === MEMBERS_URL).flush(
        page([{ user: { id: 3, email: 'ann@example.com', display_name: 'Ann Lee' } }])
    );
}

async function openFilters(fixture: ComponentFixture<AuditUserActionsBrowserComponent>, http: HttpTestingController) {
    const root: HTMLElement = fixture.nativeElement;
    buttonWithText(root, 'Filters').click();
    await render(fixture);
    http.expectOne((request) => request.url === PRESETS_URL).flush(page([]));
    buttonWithText(root, 'Builder').click();
    await render(fixture);
}

function filterGroup(root: HTMLElement, label: string): HTMLElement {
    const group = Array.from(root.querySelectorAll<HTMLElement>('app-audit-filter-group')).find(
        (item) => item.querySelector('.filter-group__title')?.textContent?.trim() === label
    );
    if (group === undefined) {
        throw new Error(`No "${label}" filter`);
    }
    return group;
}

// The filter controls measure themselves with ResizeObserver, which jsdom lacks.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

// The zone the browser reports while the user chose no display timezone; Intl may still name Kyiv by its old name.
function browserZoneIs(timeZone: string): void {
    vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({
        timeZone,
    } as Intl.ResolvedDateTimeFormatOptions);
}

function signInWithDisplayTimezone(displayTimezone: string): void {
    const user = memberOf(ORGANIZATION_A);
    const general: GeneralPreferences = {
        display_timezone: displayTimezone,
        chat_send_key: 'enter',
    };
    TestBed.inject(ProfileService).getCurrentUser().subscribe();
    TestBed.inject(HttpTestingController)
        .expectOne({ method: 'GET', url: PROFILE_URL })
        .flush({ ...user, preferences: { ...user.preferences, general } });
}

function signInWithLists(lists: Partial<ListPreferences>): void {
    const user = memberOf(ORGANIZATION_A);
    TestBed.inject(ProfileService).getCurrentUser().subscribe();
    TestBed.inject(HttpTestingController)
        .expectOne({ method: 'GET', url: PROFILE_URL })
        .flush({ ...user, preferences: { ...user.preferences, lists: { ...user.preferences.lists, ...lists } } });
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

describe('AuditUserActionsBrowserComponent', () => {
    it('looks up the members of the active org only', () => {
        const { http } = setup();
        flushSearch(http, []);

        const members = http.expectOne((request) => request.url === MEMBERS_URL);

        expect(members.request.params.get('org_ids')).toBe('1');
        expect(members.request.params.get('page_size')).toBe('200');
    });

    it('searches the picked target type by its raw recorded value', async () => {
        const { fixture, http, root } = setup();
        flushSearch(http, []);
        flushLookups(http);
        const targetTypes = http.expectOne(TARGET_TYPES_URL);
        expect(targetTypes.request.headers.get('Authorization')).toBe('Bearer audit-token');
        targetTypes.flush({ field: 'target_type', values: ['agent', 'python node'] });
        await openFilters(fixture, http);

        filterGroup(root, 'Target Type').querySelectorAll<HTMLInputElement>('.checkbox-enum__option input')[1].click();
        await render(fixture);
        buttonWithText(root, 'Apply filters').click();
        await render(fixture);

        expect(flushSearch(http, [])['filters']).toEqual({ field: 'target_type', op: 'in', value: ['python node'] });
    });

    it('searches the picked flow by id, as the target or the parent of an action', async () => {
        const { fixture, http, root } = setup();
        flushSearch(http, []);
        flushLookups(http);
        await openFilters(fixture, http);

        // the options are sorted by name, so Billing (12) comes first
        filterGroup(root, 'Flow').querySelector<HTMLInputElement>('.checkbox-enum__option input')!.click();
        await render(fixture);
        buttonWithText(root, 'Apply filters').click();
        await render(fixture);

        expect(flushSearch(http, [])['filters']).toEqual({
            op: 'or',
            children: [
                {
                    op: 'and',
                    children: [
                        { field: 'target_type', op: 'equals', value: 'flow' },
                        { field: 'target_id', op: 'in', value: ['12'] },
                    ],
                },
                {
                    op: 'and',
                    children: [
                        { field: 'parent_type', op: 'equals', value: 'flow' },
                        { field: 'parent_id', op: 'in', value: ['12'] },
                    ],
                },
            ],
        });
    });

    it('searches user actions with the typed text and no match scope', async () => {
        const { fixture, http, root } = setup();
        flushSearch(http, []);
        await render(fixture);

        const search = root.querySelector<HTMLInputElement>('input[aria-label="Search emails and names"]')!;
        search.value = 'ann';
        search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));

        expect(flushSearch(http, [])).toEqual({
            filters: { field: '__text__', op: 'contains', value: 'ann' },
            cursor: null,
            size: 20,
        });
    });

    it('lists and saves presets in the user actions domain', async () => {
        const { fixture, http, root } = setup();
        flushSearch(http, []);
        await render(fixture);

        buttonWithText(root, 'Filters').click();
        await render(fixture);
        const list = http.expectOne((request) => request.url === PRESETS_URL && request.method === 'GET');
        expect(list.request.params.get('domain')).toBe('user_actions');
        list.flush({ count: 0, next: null, previous: null, results: [] });
        await render(fixture);

        buttonWithText(root, 'Create preset').click();
        await render(fixture);
        const name = root.querySelector<HTMLInputElement>('#audit-preset-name')!;
        name.value = 'Deletes';
        name.dispatchEvent(new Event('input'));
        await render(fixture);
        buttonWithText(root, 'Save changes').click();

        const save = http.expectOne((request) => request.url === PRESETS_URL && request.method === 'POST');
        expect(save.request.params.get('domain')).toBe('user_actions');
        expect(save.request.body.name).toBe('Deletes');
        expect(save.request.body.filter_body.match_scope).toBeUndefined();
    });

    it.each([
        // a timed-out approval is recorded with no user and no API key
        { actor_email: '', actor_api_key_name: null, shown: 'System' },
        { actor_email: 'ann@example.com', actor_api_key_name: null, shown: 'ann@example.com' },
        {
            actor_email: 'ann@example.com',
            actor_api_key_name: 'Deploy bot',
            shown: 'ann@example.com via API key Deploy bot',
        },
        { actor_email: '', actor_api_key_name: 'Deploy bot', shown: 'via API key Deploy bot' },
    ])('shows "$shown" as the user of an action by $actor_email / $actor_api_key_name', async (actor) => {
        const { fixture, http, root } = setup();
        flushSearch(http, [
            { ...renamedFlow, actor_email: actor.actor_email, actor_api_key_name: actor.actor_api_key_name },
        ]);
        await render(fixture);

        const userColumn = Array.from(root.querySelectorAll('thead th')).findIndex(
            (header) => header.textContent?.trim() === 'User'
        );
        const userCell = root.querySelectorAll('tbody tr td')[userColumn];
        expect(userCell.textContent?.replace(/\s+/g, ' ').trim()).toBe(actor.shown);
    });

    it('offers no export without the user audit export permission', async () => {
        const { fixture, http, root } = setup(false);
        flushSearch(http, [renamedFlow]);
        await render(fixture);

        expect(root.querySelectorAll('app-action-dropdown-button')).toHaveLength(0);
    });

    it('exports the filtered actions as a user actions job, without a match scope', async () => {
        browserZoneIs('Europe/Kiev');
        const downloads: string[] = [];
        vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:export');
        vi.spyOn(URL, 'revokeObjectURL').mockReturnValue(undefined);
        vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
            downloads.push(this.download);
        });
        const { fixture, http, root } = setup();
        flushSearch(http, [renamedFlow]);
        await render(fixture);

        root.querySelector<HTMLButtonElement>('app-action-dropdown-button .adb__main')!.click();
        const start = http.expectOne('/auditor/api/audit/user_actions/export');
        expect(start.request.method).toBe('POST');
        expect(start.request.body).toEqual({ format: 'json', time_zone: 'Europe/Kyiv' });
        start.flush({ job_id: 'job-7' });
        // the first poll fires on timer(0); whenStable would wait for the whole polling interval
        await new Promise((resolve) => setTimeout(resolve));
        http.expectOne('/auditor/api/audit/user_actions/export/job-7').flush(new Blob(['[]']));

        expect(downloads).toHaveLength(1);
        expect(downloads[0]).toMatch(/^audit_user_actions_export_\d+\.json$/);
    });

    describe('details of an action', () => {
        function detailsToggles(root: HTMLElement): HTMLButtonElement[] {
            return Array.from(root.querySelectorAll<HTMLButtonElement>('tbody button[aria-expanded]'));
        }

        it('lists the lines of an action as plain text once its toggle is pressed', async () => {
            const { fixture, http, root } = setup();
            flushSearch(http, [changedRole]);
            await render(fixture);
            const [toggle] = detailsToggles(root);
            expect(toggle.getAttribute('aria-expanded')).toBe('false');
            expect(toggle.hasAttribute('aria-controls')).toBe(false);
            expect(root.querySelectorAll('.audit-details li')).toHaveLength(0);

            toggle.click();
            await render(fixture);

            expect(toggle.getAttribute('aria-expanded')).toBe('true');
            const details = root.querySelector(`[id="${toggle.getAttribute('aria-controls')}"]`)!;
            expect(Array.from(details.querySelectorAll('li')).map((line) => line.textContent?.trim())).toEqual([
                'Flows: View → Edit',
                'Flow "Payroll" <b>: no permissions',
            ]);
            expect(details.querySelector('b')).toBeNull();

            toggle.click();
            await render(fixture);

            expect(toggle.getAttribute('aria-expanded')).toBe('false');
            expect(root.querySelectorAll('.audit-details li')).toHaveLength(0);
        });
    });

    it('writes the export in the display timezone the user chose', async () => {
        browserZoneIs('Europe/Kiev');
        const { fixture, http, root } = setup();
        signInWithDisplayTimezone('America/New_York');
        flushSearch(http, [renamedFlow]);
        await render(fixture);

        root.querySelector<HTMLButtonElement>('app-action-dropdown-button .adb__main')!.click();

        const start = http.expectOne('/auditor/api/audit/user_actions/export');
        expect(start.request.body.time_zone).toBe('America/New_York');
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
    ])('shows $failure when an export cannot start', async ({ status, body, shown }) => {
        const { fixture, http, root } = setup();
        flushSearch(http, [renamedFlow]);
        await render(fixture);
        let toasts: ToastMessage[] = [];
        TestBed.inject(ToastService).toasts$.subscribe((current) => (toasts = current));

        root.querySelector<HTMLButtonElement>('app-action-dropdown-button .adb__main')!.click();
        http.expectOne({ method: 'POST', url: '/auditor/api/audit/user_actions/export' }).flush(body, {
            status,
            statusText: 'Failed',
        });

        expect(toasts.map(({ type, message }) => ({ type, message }))).toEqual([{ type: 'error', message: shown }]);
    });
});

describe('AuditUserActionsBrowserComponent list preferences', () => {
    const DEFAULT_PRESET_ID = 6;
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

    function flushPresets(http: HttpTestingController, presets: AuditPreset[]): void {
        const list = http.expectOne((request) => request.url === PRESETS_URL);
        expect(list.request.params.get('domain')).toBe('user_actions');
        list.flush(page(presets));
    }

    it('opens with my page size', () => {
        const { http } = setup(true, { page_size: 50 });

        expect(flushSearch(http, [])['size']).toBe(50);
    });

    it('opens with my default preset', () => {
        const { http } = setup(true, { audit_user_actions_preset_id: { 1: DEFAULT_PRESET_ID } });

        http.expectNone(SEARCH_URL);
        flushPresets(http, [billingPreset]);

        expect(flushSearch(http, [])['filters']).toEqual({ field: '__text__', op: 'contains', value: 'billing' });
    });

    it('keeps a search I run while my default preset loads', async () => {
        const { fixture, http, root } = setup(true, { audit_user_actions_preset_id: { 1: DEFAULT_PRESET_ID } });
        await render(fixture);

        const search = root.querySelector<HTMLInputElement>('input[aria-label="Search emails and names"]')!;
        search.value = 'ann';
        search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
        expect(flushSearch(http, [])['filters']).toEqual({ field: '__text__', op: 'contains', value: 'ann' });
        flushPresets(http, [billingPreset]);

        http.expectNone(SEARCH_URL);
    });
});
