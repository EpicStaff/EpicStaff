import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { ActivatedRouteSnapshot, CanActivateFn, Router, RouterStateSnapshot, UrlTree } from '@angular/router';
import { ActionCode, ActivePermissions, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ConfigService } from '../../services/config';
import { pluginActivityPermissionGuard, settingsGuard, settingsIndexGuard } from './settings.guard';

type Grants = Partial<Record<ResourceCode, ActionCode[]>>;

/** A role holding only Read on Audit. */
const AUDIT_ONLY: Grants = { [ResourceCode.Audit]: [ActionCode.Read] };

describe('settings guards', () => {
    /** Runs `guard` for a role with `grants` (and nothing that opens another page, so the default is the profile). */
    function run(
        guard: CanActivateFn,
        grants: Grants,
        isPluginsEnabled: boolean,
        isRealtimeEnabled = true
    ): string | true {
        TestBed.resetTestingModule();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                { provide: ConfigService, useValue: { isPluginsEnabled, isRealtimeEnabled } },
            ],
        });
        TestBed.inject(PermissionsService).setActivePermissions({
            org_id: 1,
            is_superadmin: false,
            role: { id: 1, name: 'Custom' },
            permissions: grants as ActivePermissions['permissions'],
        });
        const result = TestBed.runInInjectionContext(() =>
            guard({} as ActivatedRouteSnapshot, {} as RouterStateSnapshot)
        ) as boolean | UrlTree;
        return result === true ? true : TestBed.inject(Router).serializeUrl(result as UrlTree);
    }

    it('admits a role to Settings and plugin activity only when it holds the matching permission and plugins are on', () => {
        expect(run(settingsGuard, AUDIT_ONLY, true)).toBe(true);
        expect(run(settingsGuard, AUDIT_ONLY, false)).toBe('/profile');
        expect(run(settingsGuard, { [ResourceCode.Voice]: [ActionCode.Read] }, false)).toBe(true);

        expect(run(pluginActivityPermissionGuard, AUDIT_ONLY, true)).toBe(true);
        expect(run(pluginActivityPermissionGuard, AUDIT_ONLY, false)).toBe('/profile');
        expect(run(pluginActivityPermissionGuard, { [ResourceCode.Secrets]: [ActionCode.Read] }, true)).toBe(
            '/profile'
        );
    });

    it('sends the Settings index to the first tab the role may see', () => {
        expect(run(settingsIndexGuard, AUDIT_ONLY, true)).toBe('/settings/plugin-activity');
        expect(run(settingsIndexGuard, AUDIT_ONLY, false)).toBe('/profile');
        expect(run(settingsIndexGuard, { ...AUDIT_ONLY, [ResourceCode.Secrets]: [ActionCode.Read] }, true)).toBe(
            '/settings/secrets'
        );
    });

    it('sends the Settings index to the Voice tab only while voice is on', () => {
        const voiceOnly: Grants = { [ResourceCode.Voice]: [ActionCode.Read] };

        expect(run(settingsIndexGuard, voiceOnly, false, true)).toBe('/settings/voice');
        expect(run(settingsIndexGuard, voiceOnly, false, false)).toBe('/profile');
        expect(run(settingsIndexGuard, { ...voiceOnly, [ResourceCode.Secrets]: [ActionCode.Read] }, false, false)).toBe(
            '/settings/secrets'
        );
    });
});
