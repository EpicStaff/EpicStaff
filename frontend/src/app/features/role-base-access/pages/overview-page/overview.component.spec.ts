import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, OrgCapability, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { API_URL, ORGANIZATION_A } from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { OverviewComponent } from './overview.component';

/** Signs in a member of Organization A who holds `actions` on organizations there, and nothing else. */
function signInWithOrganizationActions(actions: ActionCode[]): void {
    const permissions = { [ResourceCode.Organizations]: actions } as OrgCapability['permissions'];
    const permissionsService = TestBed.inject(PermissionsService);
    permissionsService.setActivePermissions({
        org_id: ORGANIZATION_A.id,
        is_superadmin: false,
        role: { id: 3, name: 'Custom' },
        permissions,
    });
    permissionsService.applyOrgPermissions({
        is_superadmin: false,
        orgs: [{ org: ORGANIZATION_A, role: { id: 3, name: 'Custom' }, permissions }],
    });
}

function tabLabels(): string[] {
    const fixture = TestBed.createComponent(OverviewComponent);
    fixture.detectChanges();
    const host: HTMLElement = fixture.nativeElement;
    return Array.from(host.querySelectorAll('app-route-tabs a')).map((tab) => tab.textContent?.trim() ?? '');
}

// jsdom has no ResizeObserver; the page header's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('OverviewComponent tabs', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                {
                    provide: ConfigService,
                    useValue: { apiUrl: API_URL, isPluginsEnabled: false } as unknown as ConfigService,
                },
            ],
        });
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it('offers Spending Limits to a user who may update the organization', () => {
        signInWithOrganizationActions([ActionCode.Read, ActionCode.Update]);

        expect(tabLabels()).toContain('Spending Limits');
    });

    it('does not offer Spending Limits to a user who may only read the organization', () => {
        signInWithOrganizationActions([ActionCode.Read]);

        expect(tabLabels()).not.toContain('Spending Limits');
    });
});

function pluginMarketTabLabels(isSuperadmin: boolean, isPluginsEnabled: boolean): string[] {
    TestBed.configureTestingModule({
        imports: [OverviewComponent],
        providers: [
            provideRouter([]),
            { provide: PermissionsService, useValue: { isSuperadmin, can: () => true, canInAnyOrg: () => true } },
            { provide: ConfigService, useValue: { isPluginsEnabled } },
        ],
    });
    const fixture = TestBed.createComponent(OverviewComponent);
    fixture.detectChanges();
    return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('a.route-tab')).map(
        (tab) => tab.textContent?.trim() ?? ''
    );
}

describe('OverviewComponent Plugin market tab', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it.each([
        [true, true, true],
        [true, false, false],
        [false, true, false],
        [false, false, false],
    ])(
        'shows the Plugin market tab to a superadmin (%s) only with plugins enabled (%s): %s',
        (isSuperadmin, isPluginsEnabled, shown) => {
            expect(pluginMarketTabLabels(isSuperadmin, isPluginsEnabled).includes('Plugin market')).toBe(shown);
        }
    );
});
