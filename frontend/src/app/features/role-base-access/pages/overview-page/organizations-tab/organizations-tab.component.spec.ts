import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import {
    ActionCode,
    GetMeResponse,
    GetOrganizationResponse,
    MyOrgPermissionsResponse,
    Organization,
    OrgCapability,
    ResourceCode,
} from '@shared/models';
import { APP_STORAGE } from '@shared/services';
import { of } from 'rxjs';

import { activeOrgInterceptor } from '../../../../../core/interceptors/active-org.interceptor';
import { forbiddenInterceptor } from '../../../../../core/interceptors/forbidden.interceptor';
import { ActiveOrgService } from '../../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../../services/auth/profile.service';
import {
    ACTIVE_PERMISSIONS_URL,
    answerUserLoad,
    API_URL,
    memberOf,
    ORG_PERMISSIONS_URL,
    ORGANIZATION_A,
    ORGANIZATION_B,
    PROFILE_URL,
} from '../../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../../services/config';
import { SystemInfoService } from '../../../../about/services/system-info.service';
import { AllowedModelsViewDialogComponent } from '../../../components/allowed-models-view-dialog/allowed-models-view-dialog.component';
import { provideRoleBaseAccessStorages } from '../../../role-base-access.providers';
import { OrganizationsTabComponent } from './organizations-tab.component';

const ORGANIZATIONS_URL = '/api/admin/organizations/';
const ORGANIZATIONS_PAGE = '/workspace/organizations';
/** An organization the signed-in user is not a member of; its name matches a search for "a" as A's does. */
const ACME: Organization = { id: 3, name: 'Acme' };
/** The search box waits this long before it asks for the list; taken from the component, not a product limit. */
const SEARCH_DEBOUNCE_MS = 300;

function listed(organization: Organization, isActive: boolean): GetOrganizationResponse {
    return {
        ...organization,
        is_active: isActive,
        member_count: 3,
        admins: [],
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
    };
}

/** A superadmin who is also a member of `organizations` (the workspace actions are superadmin-only). */
function superadminIn(...organizations: Organization[]): GetMeResponse {
    return { ...memberOf(...organizations), is_superadmin: true };
}

// jsdom has no ResizeObserver; the confirmation dialog's buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Where a page re-entry passes through on its way back; any other page would do. */
@Component({ template: '' })
class ProfilePageStub {}

describe('OrganizationsTabComponent membership changes', () => {
    let harness: RouterTestingHarness;
    let http: HttpTestingController;

    /** Opens the organizations page and answers the list it asks for. */
    async function render(organizations: GetOrganizationResponse[]): Promise<void> {
        harness = await RouterTestingHarness.create();
        await harness.navigateByUrl(ORGANIZATIONS_PAGE, OrganizationsTabComponent);
        await answerListLoad(organizations);
    }

    /**
     * Lets the debounced filters fire and answers the latest list request they sent with `organizations`, returning
     * it. A request a later filter change replaced is left unanswered.
     */
    async function answerListLoad(organizations: GetOrganizationResponse[]): Promise<TestRequest> {
        harness.detectChanges();
        await vi.advanceTimersByTimeAsync(SEARCH_DEBOUNCE_MS);
        const requests = http.match((candidate) => candidate.url === ORGANIZATIONS_URL);
        expect(requests.length).toBeGreaterThan(0);
        const latest = requests[requests.length - 1];
        answerList(latest, organizations);
        return latest;
    }

    function answerList(request: TestRequest, organizations: GetOrganizationResponse[]): void {
        request.flush({ count: organizations.length, next: null, previous: null, results: organizations });
        harness.detectChanges();
    }

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(withInterceptors([activeOrgInterceptor, forbiddenInterceptor])),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                provideRouter([
                    { path: 'workspace/organizations', component: OrganizationsTabComponent },
                    { path: 'profile', component: ProfilePageStub },
                ]),
                // Registered as `app.config.ts` registers them: an org switch clears this page's list too.
                { provide: APP_STORAGE, useExisting: ActiveOrgService, multi: true },
                { provide: APP_STORAGE, useExisting: PermissionsService, multi: true },
                ...provideRoleBaseAccessStorages(),
            ],
        });
        http = TestBed.inject(HttpTestingController);

        // Signed in to Organization A; its account menu lists A and B.
        TestBed.inject(ProfileService).bootstrapUser().subscribe();
        answerUserLoad(http, superadminIn(ORGANIZATION_A, ORGANIZATION_B));
    });

    afterEach(() => {
        harness.fixture.destroy();
        vi.unstubAllGlobals();
        vi.useRealTimers();
        localStorage.clear();
        http.verify();
    });

    function host(): HTMLElement {
        return harness.routeNativeElement!;
    }

    function rowOf(organizationName: string): Element | undefined {
        return [...host().querySelectorAll('.table-row')].find(
            (candidate) => candidate.querySelector('.org-name')?.textContent?.trim() === organizationName
        );
    }

    function clickRowAction(organizationName: string, label: string): void {
        rowOf(organizationName)!.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!.click();
        harness.detectChanges();
    }

    /** The organizations the table lists, with the status each shows. */
    function shownOrganizations(): string[] {
        return [...host().querySelectorAll('.table-row')].map((row) => {
            const name = row.querySelector('.org-name')?.textContent?.trim();
            const status = row.querySelector('app-rbac-status-badge')?.textContent?.trim();
            return `${name}: ${status}`;
        });
    }

    function searchBox(): HTMLInputElement {
        return host().querySelector<HTMLInputElement>('app-search input')!;
    }

    function typeSearch(term: string): void {
        searchBox().value = term;
        searchBox().dispatchEvent(new Event('input'));
        harness.detectChanges();
    }

    function filterStatus(statusLabel: string): void {
        const filterButton = [...host().querySelectorAll<HTMLButtonElement>('.col-label--filter')].find((button) =>
            button.textContent?.trim().startsWith('Status')
        )!;
        filterButton.click();
        TestBed.tick();
        const option = [...document.querySelectorAll<HTMLElement>('.multi-select__item')].find(
            (item) => item.querySelector('.multi-select__item-name')?.textContent?.trim() === statusLabel
        )!;
        option.click();
        TestBed.tick();
        const saveButton = [
            ...document.querySelectorAll<HTMLButtonElement>('.multi-select__footer-actions button'),
        ].find((button) => button.textContent?.trim() === 'Save')!;
        saveButton.click();
        harness.detectChanges();
    }

    function confirmDialog(): void {
        // The dialog is rendered by the application, not by the page's fixture.
        // The native button a user presses; a click on the `app-button` host fires even while it is disabled.
        TestBed.tick();
        document.querySelector<HTMLButtonElement>('.dialog-container .confirm-button button')!.click();
        harness.detectChanges();
    }

    /** The organizations the account menu lists: the signed-in user's memberships. */
    function organizationsInMenu(): string[] {
        return (
            TestBed.inject(ProfileService)
                .currentUserSignal()
                ?.memberships.map((membership) => membership.organization.name) ?? []
        );
    }

    it('reloads the account menu after deactivating the active organization and moves the user to another one', async () => {
        await render([listed(ORGANIZATION_A, true), listed(ORGANIZATION_B, true)]);

        clickRowAction('A', 'Deactivate organization');
        confirmDialog();
        http.expectOne(`${ORGANIZATIONS_URL}${ORGANIZATION_A.id}/deactivate/`).flush(null);
        answerUserLoad(http, superadminIn(ORGANIZATION_B));
        await answerListLoad([listed(ORGANIZATION_A, false), listed(ORGANIZATION_B, true)]);

        expect(organizationsInMenu()).toEqual(['B']);
        expect(TestBed.inject(ActiveOrgService).activeOrgId()).toBe(ORGANIZATION_B.id);
    });

    it('keeps the typed search and the status filter after deactivating the active organization, and lists what the server now holds', async () => {
        await render([listed(ORGANIZATION_A, true), listed(ACME, true), listed(ORGANIZATION_B, true)]);
        typeSearch('a');
        filterStatus('Active');
        await answerListLoad([listed(ORGANIZATION_A, true), listed(ACME, true)]);

        clickRowAction('A', 'Deactivate organization');
        confirmDialog();
        http.expectOne(`${ORGANIZATIONS_URL}${ORGANIZATION_A.id}/deactivate/`).flush(null);
        answerUserLoad(http, superadminIn(ORGANIZATION_B));
        await vi.advanceTimersByTimeAsync(0);
        const refreshedList = await answerListLoad([listed(ACME, true)]);

        expect(refreshedList.request.params.get('search')).toBe('a');
        expect(refreshedList.request.params.getAll('is_active')).toEqual(['true']);
        expect(searchBox().value).toBe('a');
        expect(shownOrganizations()).toEqual(['Acme: Active']);
    });

    it('completes a reactivation issued while the refresh after a deactivation is still running', async () => {
        await render([listed(ORGANIZATION_A, true), listed(ORGANIZATION_B, true)]);

        clickRowAction('A', 'Deactivate organization');
        confirmDialog();
        http.expectOne(`${ORGANIZATIONS_URL}${ORGANIZATION_A.id}/deactivate/`).flush(null);
        harness.detectChanges();
        clickRowAction('A', 'Activate organization');
        answerUserLoad(http, superadminIn(ORGANIZATION_B));
        // The list reload after the deactivation goes out; the reactivation's reload replaces it before it is answered.
        TestBed.tick();
        await vi.advanceTimersByTimeAsync(0);
        const listAfterDeactivation = http.expectOne((candidate) => candidate.url === ORGANIZATIONS_URL);
        http.expectOne(`${ORGANIZATIONS_URL}${ORGANIZATION_A.id}/reactivate/`).flush(null);
        answerUserLoad(http, superadminIn(ORGANIZATION_B, ORGANIZATION_A));
        await answerListLoad([listed(ORGANIZATION_A, true), listed(ORGANIZATION_B, true)]);
        // A late answer to the replaced request, read before the reactivation, must not overwrite the newer list.
        if (!listAfterDeactivation.cancelled) {
            answerList(listAfterDeactivation, [listed(ORGANIZATION_A, false), listed(ORGANIZATION_B, true)]);
        }

        expect(organizationsInMenu()).toEqual(['B', 'A']);
        expect(TestBed.inject(ActiveOrgService).activeOrgId()).toBe(ORGANIZATION_B.id);
        expect(shownOrganizations()).toEqual(['A: Active', 'B: Active']);
    });

    it('reloads the account menu after reactivating an organization', async () => {
        TestBed.inject(ProfileService).clearCurrentUser();
        TestBed.inject(ProfileService).bootstrapUser().subscribe();
        answerUserLoad(http, superadminIn(ORGANIZATION_A));
        await render([listed(ORGANIZATION_A, true), listed(ORGANIZATION_B, false)]);

        clickRowAction('B', 'Activate organization');
        http.expectOne(`${ORGANIZATIONS_URL}${ORGANIZATION_B.id}/reactivate/`).flush(null);
        answerUserLoad(http, superadminIn(ORGANIZATION_A, ORGANIZATION_B));
        await answerListLoad([listed(ORGANIZATION_A, true), listed(ORGANIZATION_B, true)]);

        expect(organizationsInMenu()).toEqual(['A', 'B']);
        expect(TestBed.inject(ActiveOrgService).activeOrgId()).toBe(ORGANIZATION_A.id);
    });

    it("shows each organization's retention timezone, naming the instance zone where none was chosen", async () => {
        TestBed.inject(SystemInfoService).load();
        http.expectOne(`${API_URL}system-info/`).flush({
            version: null,
            git_ref: null,
            git_sha: null,
            commit_date: null,
            import_version: 6,
            timezone: 'Europe/Kyiv',
            features: { chats: true, plugins: false, session_audit: true, user_audit: false },
        });
        http.expectOne('/version.json').flush({});
        const config = {
            audit_retention_days: 0,
            sessions_effective_days: 30,
            conversations_effective_days: 90,
            audit_effective_days: 365,
        };

        await render([
            { ...listed(ORGANIZATION_A, true), config: { ...config, retention_timezone: 'America/Chicago' } },
            { ...listed(ORGANIZATION_B, true), config: { ...config, retention_timezone: null } },
            listed(ACME, true),
        ]);

        // the cells of a row, in column order: members, sessions, audit events, conversations, timezone
        const timezoneOf = (name: string): string | undefined =>
            rowOf(name)!.querySelectorAll('.cell-text')[4]?.textContent?.trim();
        expect(timezoneOf('A')).toBe('America/Chicago');
        expect(timezoneOf('B')).toBe('Instance default (Europe/Kyiv)');
        expect(timezoneOf('Acme')).toBe('—');
    });

    describe('viewing the allowed models of an organization the user cannot edit', () => {
        /** Signs in again as a member of A and B (not a superadmin) who may edit A only. */
        function signInAsEditorOfA(): void {
            const profileService = TestBed.inject(ProfileService);
            profileService.clearCurrentUser();
            profileService.bootstrapUser().subscribe();
            const user = memberOf(ORGANIZATION_A, ORGANIZATION_B);
            const membership = (organization: Organization, actions: ActionCode[]): OrgCapability => ({
                org: organization,
                role: { id: 3, name: 'Member' },
                permissions: { [ResourceCode.Organizations]: actions } as OrgCapability['permissions'],
            });
            const orgPermissions: MyOrgPermissionsResponse = {
                is_superadmin: false,
                orgs: [
                    membership(ORGANIZATION_A, [ActionCode.Read, ActionCode.Update]),
                    membership(ORGANIZATION_B, [ActionCode.Read]),
                ],
            };
            http.expectOne({ method: 'GET', url: PROFILE_URL }).flush(user);
            http.expectOne({ method: 'GET', url: ORG_PERMISSIONS_URL }).flush(orgPermissions);
            http.expectOne({ method: 'GET', url: ACTIVE_PERMISSIONS_URL }).flush({
                org_id: ORGANIZATION_A.id,
                is_superadmin: false,
                role: { id: 3, name: 'Member' },
                permissions: orgPermissions.orgs![0].permissions,
            });
        }

        function rowAction(organizationName: string, label: string): HTMLButtonElement | null {
            return rowOf(organizationName)!.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`);
        }

        it('shows "View allowed models" only on rows the user cannot edit', async () => {
            signInAsEditorOfA();
            await render([listed(ORGANIZATION_A, true), listed(ORGANIZATION_B, true)]);

            expect(rowAction('A', 'Edit organization')).not.toBeNull();
            expect(rowAction('A', 'View allowed models')).toBeNull();
            expect(rowAction('B', 'Edit organization')).toBeNull();
            expect(rowAction('B', 'View allowed models')).not.toBeNull();
        });

        it("opens the allowed-models dialog with the organization's id and name", async () => {
            signInAsEditorOfA();
            await render([listed(ORGANIZATION_A, true), listed(ORGANIZATION_B, true)]);
            const open = vi
                .spyOn(TestBed.inject(Dialog), 'open')
                .mockReturnValue({ closed: of(undefined) } as unknown as DialogRef<unknown, unknown>);

            clickRowAction('B', 'View allowed models');

            expect(open).toHaveBeenCalledWith(
                AllowedModelsViewDialogComponent,
                expect.objectContaining({
                    width: '560px',
                    data: { organizationId: ORGANIZATION_B.id, organizationName: 'B' },
                })
            );
        });
    });
});
