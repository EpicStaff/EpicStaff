import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { GetMeResponse } from '@shared/models';
import { ORG_SWITCH_URL_RULES, OrgSwitchUrlRule } from '@shared/services';
import { EMPTY, of } from 'rxjs';
import type { Mock } from 'vitest';

import { UnsavedChangesRegistry } from '../../../../core/services/unsaved-changes-registry.service';
import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { AuthService } from '../../../../services/auth/auth.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import { UserMenuComponent } from './user-menu.component';

// jsdom has no ResizeObserver; the tooltip-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** A feature's rule, as features register them: `/reports/<id>/…` keeps only the report. */
const keepReport: OrgSwitchUrlRule = (url) => /^\/reports\/[^/?]+/.exec(url)?.[0] ?? null;

const USER = {
    id: 1,
    email: 'ada@example.com',
    display_name: 'Ada',
    avatar_url: null,
    memberships: [
        { id: 1, organization: { id: 1, name: 'Acme' }, role: { id: 1, name: 'Member' }, joined_at: '' },
        { id: 2, organization: { id: 2, name: 'Beta' }, role: { id: 1, name: 'Member' }, joined_at: '' },
    ],
} as unknown as GetMeResponse;

describe('UserMenuComponent organization switch', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    /** Clicks the other organization in the menu while on `url`; returns the address the user lands on. */
    async function switchFrom(url: string, rules: OrgSwitchUrlRule[]): Promise<string> {
        const navigateByUrl: Mock<(target: string) => Promise<boolean>> = vi.fn(() => Promise.resolve(true));
        TestBed.configureTestingModule({
            imports: [UserMenuComponent],
            providers: [
                { provide: Router, useValue: { url, events: EMPTY, navigateByUrl } },
                { provide: ToastService, useValue: { error: vi.fn() } },
                { provide: UnsavedChangesRegistry, useValue: { canLeave: () => of(true) } },
                { provide: ProfileService, useValue: { switchOrg: () => of(undefined) } },
                {
                    provide: PermissionsService,
                    useValue: { canAccessWorkspace: () => false, canOpenDashboard: () => false },
                },
                { provide: AuthService, useValue: {} },
                ...rules.map((rule) => ({ provide: ORG_SWITCH_URL_RULES, useValue: rule, multi: true })),
            ],
        });
        TestBed.inject(ActiveOrgService).set(1);
        const fixture = TestBed.createComponent(UserMenuComponent);
        fixture.componentRef.setInput('user', USER);
        fixture.detectChanges();

        const orgRows = (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
            '[data-test="account-menu-organization"]'
        );
        orgRows[1].click();
        await Promise.resolve();

        // The first navigation remounts the page through /profile; the second is the target.
        return navigateByUrl.mock.calls[1][0];
    }

    it.each<[string, string, OrgSwitchUrlRule[], string]>([
        ["a feature's rule maps its address", '/reports/12/pages/3?zoom=2', [keepReport], '/reports/12'],
        ['no rule answers for the address', '/knowledge-sources', [keepReport], '/knowledge-sources'],
        ['a flow maps to its list', '/flows/42', [keepReport], '/flows/my'],
        ['a session maps to the sessions list', '/graph/7', [keepReport], '/sessions'],
    ])('lands where expected when %s', async (_case, from, rules, expected) => {
        expect(await switchFrom(from, rules)).toBe(expected);
    });
});
