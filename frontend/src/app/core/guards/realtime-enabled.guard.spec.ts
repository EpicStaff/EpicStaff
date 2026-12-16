import { TestBed } from '@angular/core/testing';
import { ActivatedRouteSnapshot, Router, RouterStateSnapshot, UrlTree } from '@angular/router';

import { PermissionsService } from '../../services/auth/permissions.service';
import { ConfigService } from '../../services/config';
import { realtimeEnabledGuard } from './realtime-enabled.guard';

describe('realtimeEnabledGuard', () => {
    function run(isRealtimeEnabled: boolean): boolean | UrlTree {
        TestBed.configureTestingModule({
            providers: [
                { provide: ConfigService, useValue: { isRealtimeEnabled } as unknown as ConfigService },
                {
                    provide: PermissionsService,
                    useValue: { resolveDefaultRoute: () => '/flows/my' } as unknown as PermissionsService,
                },
            ],
        });
        return TestBed.runInInjectionContext(() =>
            realtimeEnabledGuard({} as ActivatedRouteSnapshot, {} as RouterStateSnapshot)
        ) as boolean | UrlTree;
    }

    it('lets the voice pages open when voice is on', () => {
        expect(run(true)).toBe(true);
    });

    it('sends the user to their default page when voice is off', () => {
        const result = run(false);

        expect(result).toBeInstanceOf(UrlTree);
        expect(TestBed.inject(Router).serializeUrl(result as UrlTree)).toBe('/flows/my');
    });
});
