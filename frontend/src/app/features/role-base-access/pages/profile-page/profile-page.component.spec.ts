import { Dialog } from '@angular/cdk/dialog';
import { signal, WritableSignal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ApiKeyStatus, GetMeResponse, GetMyApiKeyResponse } from '@shared/models';
import { of } from 'rxjs';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { AuthService } from '../../../../services/auth/auth.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import { ProfileApiKeysTabComponent } from './api-keys-tab/profile-api-keys-tab.component';
import { ProfilePageComponent } from './profile-page.component';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function apiKey(id: number, status: ApiKeyStatus, org = { id: 1, name: 'Acme' }): GetMyApiKeyResponse {
    return {
        id,
        name: 'CI key',
        prefix: 'es_abc',
        created_at: '2026-01-01T00:00:00Z',
        expires_at: null,
        last_used_at: null,
        revoked_at: status === ApiKeyStatus.REVOKED ? '2026-02-01T00:00:00Z' : null,
        status,
        org_id: org.id,
        org_name: org.name,
    };
}

describe('ProfilePageComponent with the API keys tab open', () => {
    let getMyApiKeys: ReturnType<typeof vi.fn>;
    let openDialog: ReturnType<typeof vi.fn>;
    let currentUser: WritableSignal<GetMeResponse | null>;

    afterEach(() => {
        TestBed.inject(ActiveOrgService).clear();
        vi.unstubAllGlobals();
    });

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        getMyApiKeys = vi.fn();
        openDialog = vi.fn();
        const user = {
            id: 1,
            email: 'user@example.com',
            display_name: 'Test User',
            avatar_url: null,
            is_superadmin: false,
            memberships: [],
        } as unknown as GetMeResponse;
        currentUser = signal<GetMeResponse | null>(user);
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    {
                        path: 'profile',
                        component: ProfilePageComponent,
                        children: [{ path: 'api-keys', component: ProfileApiKeysTabComponent }],
                    },
                ]),
                { provide: Dialog, useValue: { open: openDialog } as unknown as Dialog },
                {
                    provide: ProfileService,
                    useValue: {
                        currentUserSignal: currentUser,
                        getMyApiKeys,
                    } as unknown as ProfileService,
                },
                { provide: AuthService, useValue: {} as AuthService },
                { provide: ToastService, useValue: { error: vi.fn() } as unknown as ToastService },
            ],
        });
    });

    function renderedStatuses(harness: RouterTestingHarness): string[] {
        const element: HTMLElement = harness.fixture.nativeElement;
        return Array.from(element.querySelectorAll('app-profile-api-keys-tab app-rbac-status-badge')).map(
            (badge) => badge.textContent?.trim() ?? ''
        );
    }

    async function openApiKeysTab(): Promise<RouterTestingHarness> {
        const harness = await RouterTestingHarness.create();
        await harness.navigateByUrl('/profile/api-keys', ProfilePageComponent);
        return harness;
    }

    function clickChangePassword(harness: RouterTestingHarness): void {
        const element: HTMLElement = harness.fixture.nativeElement;
        const changePasswordButton = Array.from(element.querySelectorAll<HTMLElement>('app-button')).find(
            (button) => button.textContent?.trim() === 'Change password'
        )!;
        changePasswordButton.querySelector('button')!.click();
    }

    // The server revokes every API key on a password change; a completed change must reload them.
    it('shows the keys as revoked after a completed password change', async () => {
        getMyApiKeys.mockReturnValueOnce(of([apiKey(1, ApiKeyStatus.ACTIVE)]));
        const harness = await openApiKeysTab();
        expect(renderedStatuses(harness)).toEqual(['Active']);

        getMyApiKeys.mockReturnValueOnce(of([apiKey(1, ApiKeyStatus.REVOKED)]));
        openDialog.mockReturnValue({ closed: of(true) });
        clickChangePassword(harness);
        harness.detectChanges();

        expect(renderedStatuses(harness)).toEqual(['Revoked']);
    });

    function createButton(harness: RouterTestingHarness): HTMLButtonElement {
        const element: HTMLElement = harness.fixture.nativeElement;
        const host = Array.from(element.querySelectorAll<HTMLElement>('app-profile-api-keys-tab app-button')).find(
            (button) => button.textContent?.trim() === 'Create API key'
        )!;
        return host.querySelector('button')!;
    }

    // The key limit is per organization: only the active organization's active keys count towards it.
    it.each([
        { situation: 'without an active organization', activeOrgId: null, keysIn: [] as number[], opens: false },
        {
            situation: 'at five active keys in the active organization',
            activeOrgId: 1,
            keysIn: [1, 1, 1, 1, 1],
            opens: false,
        },
        {
            situation: 'with five active keys in other organizations',
            activeOrgId: 1,
            keysIn: [2, 2, 3, 3, 3],
            opens: true,
        },
    ])('opens the create dialog $situation: $opens', async ({ activeOrgId, keysIn, opens }) => {
        TestBed.inject(ActiveOrgService).set(activeOrgId);
        getMyApiKeys.mockReturnValue(
            of(
                keysIn.map((orgId, index) =>
                    apiKey(index + 1, ApiKeyStatus.ACTIVE, { id: orgId, name: `Org ${orgId}` })
                )
            )
        );
        openDialog.mockReturnValue({ closed: of(undefined) });

        const harness = await openApiKeysTab();
        createButton(harness).click();

        expect(openDialog.mock.calls.length).toBe(opens ? 1 : 0);
    });
});
