import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { AdminCreateUserResponse, GetOrganizationResponse, OrganizationRetention } from '@shared/models';
import { EMPTY, of, Subject } from 'rxjs';
import type { Mock } from 'vitest';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { SystemInfo } from '../../../about/models/system-info.model';
import { SystemInfoService } from '../../../about/services/system-info.service';
import { OrganizationModelPolicy } from '../../models/model-policy.model';
import { AdminUserService } from '../../services/admin/admin-user.service';
import { RolesService } from '../../services/admin/roles.service';
import { CreateOrganizationDialogComponent } from './create-organization-dialog.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const API_URL = '/api/';
const ORG_ID = 7;
const SELF_ID = 1;
const MEMBER_ID = 2;
const MEMBER_ROLE_ID = 3;
const MEMBERSHIP_ID = 100;
const ORGANIZATION_URL = `${API_URL}admin/organizations/${ORG_ID}/`;
const RETENTION_URL = `${ORGANIZATION_URL}retention/`;
const MEMBERSHIPS_URL = `${API_URL}admin/memberships/`;
const MODEL_POLICY_URL = `${ORGANIZATION_URL}model-policy/`;

const DECISION_POLICY = { enabled_decision_models: null, decision_llm_allowed: true };
const CATALOG_COUNTS = { llm: 10, embedding: 2, decision: 12 };
const MODEL_POLICY: OrganizationModelPolicy = {
    enabled_llm_models: null,
    enabled_embedding_models: null,
    custom_models_allowed: true,
    ...DECISION_POLICY,
    catalog_counts: CATALOG_COUNTS,
    updated_at: null,
    updated_by: null,
};

const ORGANIZATION: GetOrganizationResponse = {
    id: ORG_ID,
    name: 'Acme',
    is_active: true,
    member_count: 1,
    admins: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    config: {
        audit_retention_days: 0,
        sessions_effective_days: 90,
        conversations_effective_days: 90,
        audit_effective_days: 90,
        retention_timezone: null,
    },
};

// Every type is on its 90-day instance default, so 365 days raises a retention and 30 days lowers it.
const RETENTION: OrganizationRetention = {
    org_id: ORG_ID,
    sessions_days: null,
    sessions_effective_days: 90,
    conversations_days: null,
    conversations_effective_days: 90,
    audit_days: null,
    audit_effective_days: 90,
    timezone: null,
    updated_at: null,
    updated_by: null,
    retention_policy: {
        sessions: { default_days: 90, max_days: null, min_days: null, allowed: [30, 90, 365] },
        conversations: { default_days: 90, max_days: null, min_days: null, allowed: [30, 90, 365] },
        audit: { default_days: 90, max_days: null, min_days: null, allowed: [30, 90, 365] },
    },
    dashboard_refresh_minutes: null,
    dashboard_refresh_daily_at: null,
    dashboard_refresh_policy: { default_minutes: 60, min_minutes: 15, max_minutes: 1440 },
};

const MEMBER: AdminCreateUserResponse = {
    id: MEMBER_ID,
    email: 'member@example.com',
    avatar_url: '',
    display_name: 'Member',
    is_superadmin: false,
    is_active: true,
    last_login: null,
    memberships: [
        {
            id: MEMBERSHIP_ID,
            organization: { id: ORG_ID, name: ORGANIZATION.name },
            role: { id: MEMBER_ROLE_ID, name: 'Member' },
            joined_at: '2026-01-01T00:00:00Z',
        },
    ],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
};

function configureDialog(
    dialogData: GetOrganizationResponse | null,
    dialogRef: { close: Mock; keydownEvents: typeof EMPTY; backdropClick: typeof EMPTY },
    toast: { success: Mock; error: Mock },
    confirmation: Subject<ConfirmationResult>
): void {
    TestBed.configureTestingModule({
        imports: [CreateOrganizationDialogComponent],
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: API_URL } },
            { provide: DialogRef, useValue: dialogRef },
            { provide: DIALOG_DATA, useValue: dialogData },
            { provide: ToastService, useValue: toast },
            { provide: ConfirmationDialogService, useValue: { confirm: () => confirmation } },
            { provide: PermissionsService, useValue: { isSuperadmin: true, canInOrg: () => true } },
            {
                provide: ProfileService,
                useValue: { currentUserSignal: signal({ id: SELF_ID }), getCurrentUser: () => of({}) },
            },
            {
                provide: AdminUserService,
                useValue: { getUsers: () => of({ count: 1, next: null, previous: null, results: [MEMBER] }) },
            },
            {
                provide: RolesService,
                useValue: {
                    loadAssignableRoles: () =>
                        of({ built_in_roles: [], results: [], count: 0, next: null, previous: null }),
                },
            },
        ],
    });
}

/** Loads the installation's system info, as the sidenav does, with the given timezone. */
function loadSystemInfo(http: HttpTestingController, timezone: string): void {
    TestBed.inject(SystemInfoService).load();
    http.match((request) => !request.url.endsWith('system-info/')).forEach((request) => request.flush(null));
    http.expectOne((request) => request.url.endsWith('system-info/')).flush({
        version: null,
        git_ref: null,
        git_sha: null,
        commit_date: null,
        import_version: 6,
        timezone,
        features: { chats: true, plugins: false, session_audit: true, user_audit: false },
    } satisfies SystemInfo);
}

describe('CreateOrganizationDialogComponent saving an organization', () => {
    let fixture: ComponentFixture<CreateOrganizationDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: { close: Mock; keydownEvents: typeof EMPTY; backdropClick: typeof EMPTY };
    let toast: { success: Mock; error: Mock };
    let confirmation: Subject<ConfirmationResult>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = { close: vi.fn(), keydownEvents: EMPTY, backdropClick: EMPTY };
        toast = { success: vi.fn(), error: vi.fn() };
        confirmation = new Subject<ConfirmationResult>();

        configureDialog(ORGANIZATION, dialogRef, toast, confirmation);
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CreateOrganizationDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        settle();
        http.expectOne({ method: 'GET', url: RETENTION_URL }).flush(RETENTION);
        http.expectOne({ method: 'GET', url: MODEL_POLICY_URL }).flush(MODEL_POLICY);
        settle();
    });

    afterEach(() => vi.unstubAllGlobals());

    function settle(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function saveButton(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('header app-button[type="primary"] button')!;
    }

    /** Save is blocked while a save is running (aria-disabled, so it keeps the focus) or the input is invalid (disabled). */
    function saveIsBlocked(): boolean {
        return saveButton().disabled || saveButton().getAttribute('aria-disabled') === 'true';
    }

    function clickSave(): void {
        saveButton().click();
        settle();
    }

    function additionalSettingsToggle(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('.additional-settings__toggle')!;
    }

    function additionalSettingsExpanded(): string | null {
        return additionalSettingsToggle().getAttribute('aria-expanded');
    }

    function retentionColumn(label: string): HTMLElement {
        return Array.from(element.querySelectorAll<HTMLElement>('.data-retention__column')).find(
            (column) => column.querySelector('.data-retention__column-label')?.textContent?.trim() === label
        )!;
    }

    function chooseRetention(label: string, optionName: string): void {
        retentionColumn(label).querySelector<HTMLButtonElement>('.selector__btn')!.click();
        settle();
        const option = Array.from(document.querySelectorAll<HTMLElement>('.selector__option')).find(
            (candidate) => candidate.querySelector('.selector__text')?.textContent?.trim() === optionName
        )!;
        option.click();
        settle();
    }

    /** Unticks the existing member, so saving has a membership removal to commit. */
    function removeMember(): void {
        const memberRow = Array.from(element.querySelectorAll<HTMLElement>('.table-row')).find(
            (row) => row.querySelector('.user-email')?.textContent?.trim() === MEMBER.email
        )!;
        memberRow.querySelector<HTMLInputElement>('.table-cell.checkbox input[type="checkbox"]')!.click();
        settle();
    }

    function expectNoMembersRequest(): void {
        http.expectNone((request) => request.url.startsWith(MEMBERSHIPS_URL));
        http.verify();
    }

    function cancelButton(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('header app-button[type="outline-primary"] button')!;
    }

    function pressCustomModelsSwitch(): void {
        element
            .querySelector<HTMLInputElement>('app-allowed-models-section app-toggle-switch input[type="checkbox"]')!
            .click();
        settle();
    }

    function flushOrganizationUpdate(): void {
        http.expectOne({ method: 'PATCH', url: ORGANIZATION_URL }).flush(ORGANIZATION);
        settle();
    }

    it('opens and closes the additional settings, collapsed at first', () => {
        expect(additionalSettingsExpanded()).toBe('false');

        additionalSettingsToggle().click();
        settle();
        expect(additionalSettingsExpanded()).toBe('true');

        additionalSettingsToggle().click();
        settle();
        expect(additionalSettingsExpanded()).toBe('false');
    });

    it('saves the organization, then the retention, then commits the members, and closes', () => {
        chooseRetention('Sessions', '1 year');
        removeMember();

        clickSave();
        flushOrganizationUpdate();
        http.expectNone((request) => request.url.startsWith(MEMBERSHIPS_URL));
        http.expectOne({ method: 'PATCH', url: RETENTION_URL }).flush({
            ...RETENTION,
            sessions_days: 365,
            sessions_effective_days: 365,
        });
        settle();
        http.expectOne({ method: 'DELETE', url: `${MEMBERSHIPS_URL}${MEMBERSHIP_ID}/` }).flush(null);
        settle();

        http.verify();
        expect(dialogRef.close).toHaveBeenCalledWith(true);
        expect(toast.error).not.toHaveBeenCalled();
    });

    it('stops before the members commit and keeps the dialog open when the retention save fails', () => {
        chooseRetention('Sessions', '1 year');
        removeMember();

        clickSave();
        flushOrganizationUpdate();
        http.expectOne({ method: 'PATCH', url: RETENTION_URL }).flush(
            { type: 'server_error', errors: [{ code: 'unknown', detail: 'Server error', attr: null, context: null }] },
            { status: 500, statusText: 'Internal Server Error' }
        );
        settle();

        expectNoMembersRequest();
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalledTimes(1);
        expect(saveIsBlocked()).toBe(false);
    });

    it('shows retention field errors inline under their select, opening the collapsed settings, without a toast', () => {
        chooseRetention('Sessions', '1 year');
        removeMember();
        expect(additionalSettingsExpanded()).toBe('false');

        clickSave();
        flushOrganizationUpdate();
        http.expectOne({ method: 'PATCH', url: RETENTION_URL }).flush(
            {
                type: 'validation_error',
                errors: [
                    {
                        code: 'invalid',
                        detail: 'Exceeds the instance maximum.',
                        attr: 'sessions_days',
                        context: null,
                    },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        settle();

        expect(retentionColumn('Sessions').querySelector('app-validation-errors')?.textContent).toContain(
            'Exceeds the instance maximum.'
        );
        expect(additionalSettingsExpanded()).toBe('true');
        expect(toast.error).not.toHaveBeenCalled();
        expectNoMembersRequest();
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(saveIsBlocked()).toBe(false);
    });

    it('re-enables Save and sends nothing when the retention lowering is cancelled', () => {
        chooseRetention('Sessions', '30 days');

        clickSave();
        expect(saveIsBlocked()).toBe(true);

        confirmation.next(false);
        confirmation.complete();
        settle();

        expect(saveIsBlocked()).toBe(false);
        expect(dialogRef.close).not.toHaveBeenCalled();
        http.verify();
    });

    it('saves the organization without a retention or model policy request when neither changed', () => {
        clickSave();
        flushOrganizationUpdate();

        http.expectNone({ method: 'PATCH', url: RETENTION_URL });
        http.expectNone({ method: 'PATCH', url: MODEL_POLICY_URL });
        http.verify();
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });
    function timezoneSelector(): HTMLElement {
        return element.querySelector<HTMLElement>('app-timezone-selector')!;
    }

    function chooseTimezone(optionText: string): void {
        timezoneSelector().querySelector<HTMLButtonElement>('.tz-selector__btn')!.click();
        settle();
        const option = Array.from(document.querySelectorAll<HTMLElement>('.tz-selector__option')).find((candidate) =>
            candidate.textContent?.includes(optionText)
        )!;
        option.click();
        settle();
    }

    it('sends no timezone key when only the retention days change', () => {
        chooseRetention('Sessions', '1 year');

        clickSave();
        flushOrganizationUpdate();
        const retentionRequest = http.expectOne({ method: 'PATCH', url: RETENTION_URL });
        retentionRequest.flush({ ...RETENTION, sessions_days: 365, sessions_effective_days: 365 });
        settle();

        expect(retentionRequest.request.body).toEqual({ sessions_days: 365 });
    });

    it('names the installation timezone on the instance default option once system info is loaded', () => {
        loadSystemInfo(http, 'Europe/Kyiv');
        settle();

        expect(timezoneSelector().querySelector('.tz-selector__text')!.textContent!.trim()).toBe(
            'Instance default (Europe/Kyiv)'
        );
    });

    it('sends only a changed timezone, without the lowering confirmation', () => {
        chooseTimezone('Europe/Kyiv');

        clickSave();
        flushOrganizationUpdate();
        const retentionRequest = http.expectOne({ method: 'PATCH', url: RETENTION_URL });
        retentionRequest.flush({ ...RETENTION, timezone: 'Europe/Kyiv' });
        settle();

        expect(retentionRequest.request.body).toEqual({ timezone: 'Europe/Kyiv' });
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it('sends null when the stored zone is switched back to the instance default', () => {
        http.verify();
        TestBed.resetTestingModule();
        configureDialog(ORGANIZATION, dialogRef, toast, confirmation);
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CreateOrganizationDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        settle();
        http.expectOne({ method: 'GET', url: RETENTION_URL }).flush({
            ...RETENTION,
            timezone: 'Europe/Kyiv',
        });
        settle();

        chooseTimezone('Instance default');
        clickSave();
        flushOrganizationUpdate();
        const retentionRequest = http.expectOne({ method: 'PATCH', url: RETENTION_URL });
        retentionRequest.flush(RETENTION);
        settle();

        expect(retentionRequest.request.body).toEqual({ timezone: null });
    });

    it('shows a rejected timezone inline and keeps the dialog open', () => {
        chooseTimezone('Europe/Kyiv');

        clickSave();
        flushOrganizationUpdate();
        http.expectOne({ method: 'PATCH', url: RETENTION_URL }).flush(
            {
                type: 'validation_error',
                errors: [{ code: 'invalid', detail: 'Server rejected this zone', attr: 'timezone', context: null }],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        settle();

        expect(element.textContent).toContain('Server rejected this zone');
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('saves a pressed custom-models switch after the retention and before the members', () => {
        chooseRetention('Sessions', '1 year');
        removeMember();
        pressCustomModelsSwitch();
        http.expectNone({ method: 'PATCH', url: MODEL_POLICY_URL });

        clickSave();
        flushOrganizationUpdate();
        http.expectNone({ method: 'PATCH', url: MODEL_POLICY_URL });
        http.expectOne({ method: 'PATCH', url: RETENTION_URL }).flush({
            ...RETENTION,
            sessions_days: 365,
            sessions_effective_days: 365,
        });
        settle();
        http.expectNone((request) => request.url.startsWith(MEMBERSHIPS_URL));
        const policyRequest = http.expectOne({ method: 'PATCH', url: MODEL_POLICY_URL });
        expect(policyRequest.request.body).toEqual({ custom_models_allowed: false });
        policyRequest.flush({ ...MODEL_POLICY, custom_models_allowed: false, pruned: { llm: 0, embedding: 0 } });
        settle();
        http.expectOne({ method: 'DELETE', url: `${MEMBERSHIPS_URL}${MEMBERSHIP_ID}/` }).flush(null);
        settle();

        http.verify();
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it('sends no model policy change when the dialog is cancelled after pressing the switch', () => {
        pressCustomModelsSwitch();

        cancelButton().click();
        settle();

        http.verify();
        expect(dialogRef.close).toHaveBeenCalledWith();
    });

    it('stops before the members and keeps the dialog open when the model policy save fails', () => {
        removeMember();
        pressCustomModelsSwitch();

        clickSave();
        flushOrganizationUpdate();
        http.expectOne({ method: 'PATCH', url: MODEL_POLICY_URL }).flush(
            { message: 'Server error' },
            { status: 500, statusText: 'Internal Server Error' }
        );
        settle();

        expectNoMembersRequest();
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalledTimes(1);
        expect(toast.success).not.toHaveBeenCalled();
        expect(saveIsBlocked()).toBe(false);
    });

    function chooseScheduleMode(optionName: string): void {
        element.querySelector<HTMLButtonElement>('.dashboard-schedule__mode .selector__btn')!.click();
        settle();
        const option = Array.from(document.querySelectorAll<HTMLElement>('.selector__option')).find(
            (candidate) => candidate.querySelector('.selector__text')?.textContent?.trim() === optionName
        )!;
        option.click();
        settle();
    }

    it('sends the dashboard schedule in the retention request', () => {
        chooseScheduleMode('Every day at');

        clickSave();
        flushOrganizationUpdate();
        const request = http.expectOne({ method: 'PATCH', url: RETENTION_URL });
        expect(request.request.body).toEqual({ dashboard_refresh_minutes: null, dashboard_refresh_daily_at: '06:00' });
        request.flush({ ...RETENTION, dashboard_refresh_daily_at: '06:00' });
        settle();

        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it('sends days, timezone and dashboard schedule changed together in one retention request', () => {
        chooseRetention('Sessions', '1 year');
        chooseTimezone('Europe/Kyiv');
        chooseScheduleMode('Every N minutes');

        clickSave();
        flushOrganizationUpdate();
        const request = http.expectOne({ method: 'PATCH', url: RETENTION_URL });
        request.flush({ ...RETENTION, sessions_days: 365, timezone: 'Europe/Kyiv', dashboard_refresh_minutes: 60 });
        settle();

        expect(request.request.body).toEqual({
            sessions_days: 365,
            timezone: 'Europe/Kyiv',
            dashboard_refresh_minutes: 60,
            dashboard_refresh_daily_at: null,
        });
        http.verify();
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it('asks to confirm a lowering once and then sends the timezone in the same single request', () => {
        chooseRetention('Sessions', '30 days');
        chooseTimezone('Europe/Kyiv');

        clickSave();
        http.verify();

        confirmation.next(true);
        confirmation.complete();
        settle();
        flushOrganizationUpdate();
        const request = http.expectOne({ method: 'PATCH', url: RETENTION_URL });
        request.flush({ ...RETENTION, sessions_days: 30, timezone: 'Europe/Kyiv' });
        settle();

        expect(request.request.body).toEqual({ sessions_days: 30, timezone: 'Europe/Kyiv' });
        http.verify();
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it('shows each rejected field inline under its own field, without a toast, and keeps the dialog open', () => {
        chooseTimezone('Europe/Kyiv');
        chooseScheduleMode('Every N minutes');

        clickSave();
        flushOrganizationUpdate();
        http.expectOne({ method: 'PATCH', url: RETENTION_URL }).flush(
            {
                type: 'validation_error',
                errors: [
                    { code: 'invalid', detail: 'Zone rejected by server', attr: 'timezone', context: null },
                    {
                        code: 'invalid',
                        detail: 'Must be a whole number from 15 to 1440, or null for the default.',
                        attr: 'dashboard_refresh_minutes',
                        context: null,
                    },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        settle();

        const timezoneField = element.querySelector('.data-retention__timezone')!;
        expect(timezoneField.textContent).toContain('Zone rejected by server');
        expect(timezoneField.textContent).not.toContain('Must be a whole number');
        const schedule = element.querySelector('.dashboard-schedule__mode')!.closest('.control')!;
        expect(schedule.textContent).toContain('Must be a whole number from 15 to 1440');
        expect(schedule.textContent).not.toContain('Zone rejected by server');
        expect(toast.error).not.toHaveBeenCalled();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('shows an error toast when a 400 also carries an error that belongs to no field', () => {
        chooseTimezone('Europe/Kyiv');

        clickSave();
        flushOrganizationUpdate();
        http.expectOne({ method: 'PATCH', url: RETENTION_URL }).flush(
            {
                type: 'validation_error',
                errors: [
                    { code: 'invalid', detail: 'Zone rejected by server', attr: 'timezone', context: null },
                    { code: 'invalid', detail: 'Whole request rejected', attr: null, context: null },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        settle();

        expect(toast.error).toHaveBeenCalledTimes(1);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });
});

describe('CreateOrganizationDialogComponent creating an organization', () => {
    const CREATED: GetOrganizationResponse = { ...ORGANIZATION, id: 21, name: 'Fresh Org' };
    const CREATE_URL = `${API_URL}admin/organizations/`;
    const CREATED_RETENTION_URL = `${CREATE_URL}${CREATED.id}/retention/`;

    let fixture: ComponentFixture<CreateOrganizationDialogComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;
    let dialogRef: { close: Mock; keydownEvents: typeof EMPTY; backdropClick: typeof EMPTY };
    let toast: { success: Mock; error: Mock };

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        dialogRef = { close: vi.fn(), keydownEvents: EMPTY, backdropClick: EMPTY };
        toast = { success: vi.fn(), error: vi.fn() };
        configureDialog(null, dialogRef, toast, new Subject<ConfirmationResult>());
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CreateOrganizationDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        settle();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        document.querySelectorAll('.cdk-overlay-container').forEach((overlay) => overlay.remove());
    });

    function settle(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function nameInput(): HTMLInputElement {
        return element.querySelector<HTMLInputElement>('[data-test="organization-dialog-name-input"] input')!;
    }

    function createOrganization(): void {
        nameInput().value = CREATED.name;
        nameInput().dispatchEvent(new Event('input'));
        settle();
        element.querySelector<HTMLButtonElement>('header app-button[type="primary"] button')!.click();
        settle();
        http.expectOne({ method: 'POST', url: CREATE_URL }).flush(CREATED);
        settle();
    }

    function chooseTimezone(optionText: string): void {
        element.querySelector<HTMLButtonElement>('app-timezone-selector .tz-selector__btn')!.click();
        settle();
        const option = Array.from(document.querySelectorAll<HTMLElement>('.tz-selector__option')).find((candidate) =>
            candidate.textContent?.includes(optionText)
        )!;
        option.click();
        settle();
    }

    it('offers the plain instance default and sends no retention request when no zone is picked', () => {
        expect(element.querySelector('app-timezone-selector .tz-selector__text')!.textContent!.trim()).toBe(
            'Instance default'
        );

        createOrganization();

        http.expectNone((request) => request.url.endsWith('/retention/'));
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it('names the installation timezone on the instance default option once system info is loaded', () => {
        loadSystemInfo(http, 'Europe/Kyiv');
        settle();

        expect(element.querySelector('app-timezone-selector .tz-selector__text')!.textContent!.trim()).toBe(
            'Instance default (Europe/Kyiv)'
        );
    });

    it('saves a picked zone for the new organization after it is created', () => {
        chooseTimezone('Europe/Kyiv');

        createOrganization();
        const retentionRequest = http.expectOne({ method: 'PATCH', url: CREATED_RETENTION_URL });
        retentionRequest.flush({ ...RETENTION, org_id: CREATED.id, timezone: 'Europe/Kyiv' });
        settle();

        expect(retentionRequest.request.body).toEqual({ timezone: 'Europe/Kyiv' });
        expect(dialogRef.close).toHaveBeenCalledWith(true);
    });

    it('closes with an error toast when the zone cannot be saved after the organization was created', () => {
        chooseTimezone('Europe/Kyiv');

        createOrganization();
        http.expectOne({ method: 'PATCH', url: CREATED_RETENTION_URL }).flush(
            { type: 'server_error', errors: [{ code: 'unknown', detail: 'Server error', attr: null, context: null }] },
            { status: 500, statusText: 'Internal Server Error' }
        );
        settle();

        expect(dialogRef.close).toHaveBeenCalled();
        expect(toast.error).toHaveBeenCalledTimes(1);
    });
});
