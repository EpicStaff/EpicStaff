import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { OverviewComponent } from './overview.component';

// jsdom has no ResizeObserver; the overflow directive in the header only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function tabLabels(isSuperadmin: boolean, isPluginsEnabled: boolean): string[] {
    TestBed.configureTestingModule({
        imports: [OverviewComponent],
        providers: [
            provideRouter([]),
            { provide: PermissionsService, useValue: { isSuperadmin, canInAnyOrg: () => true } },
            { provide: ConfigService, useValue: { isPluginsEnabled } },
        ],
    });
    const fixture = TestBed.createComponent(OverviewComponent);
    fixture.detectChanges();
    return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('a.route-tab')).map(
        (tab) => tab.textContent?.trim() ?? ''
    );
}

describe('OverviewComponent', () => {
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
            expect(tabLabels(isSuperadmin, isPluginsEnabled).includes('Plugin market')).toBe(shown);
        }
    );
});
