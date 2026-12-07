import { BreakpointObserver, BreakpointState } from '@angular/cdk/layout';
import { Component, input, output } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { Observable, of } from 'rxjs';

import { provideGuidedTours, TOUR_PROGRESS_STORE } from '../../core/guided-tour';
import { TOUR_RENDERER_LOADER } from '../../core/guided-tour/renderer/tour-renderer';
import { FakeTourProgressStore, FakeTourRenderer } from '../../core/guided-tour/testing/guided-tour-testing';
import { pluginPageMatcher } from '../../features/plugins/pages/plugin-host-page/plugin-page.matcher';
import { AppReturnUrlService } from '../../features/plugins/services/app-return-url.service';
import { MainLayoutComponent } from './main-layout.component';
import { LeftSidebarComponent } from './sidenav/sidenav.component';

// The real sidenav pulls in the org and user menus, and the inbox stream.
@Component({ selector: 'app-left-sidebar', template: '' })
class SidebarStubComponent {
    readonly width = input<number>();
    readonly inDrawer = input(false);
    readonly expandedToggle = output<void>();
}

@Component({ template: '' })
class PageStubComponent {}

describe('MainLayoutComponent', () => {
    let harness: RouterTestingHarness;

    beforeEach(async () => {
        localStorage.clear();
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    {
                        path: '',
                        component: MainLayoutComponent,
                        children: [
                            { path: 'agents', component: PageStubComponent },
                            { path: 'profile', component: PageStubComponent },
                            { path: 'chat-bindings/all', component: PageStubComponent },
                            { matcher: pluginPageMatcher, component: PageStubComponent },
                        ],
                    },
                    // A page without this layout, as the plugin sign-in's organization chooser.
                    { path: 'plugin-choose-org', component: PageStubComponent },
                ]),
                {
                    provide: BreakpointObserver,
                    useValue: { observe: (): Observable<BreakpointState> => of({ matches: false, breakpoints: {} }) },
                },
                provideGuidedTours(),
                { provide: TOUR_PROGRESS_STORE, useValue: new FakeTourProgressStore() },
                { provide: TOUR_RENDERER_LOADER, useValue: async () => new FakeTourRenderer() },
            ],
        });
        TestBed.overrideComponent(MainLayoutComponent, {
            remove: { imports: [LeftSidebarComponent] },
            add: { imports: [SidebarStubComponent] },
        });
        harness = await RouterTestingHarness.create('/chat-bindings/all');
    });

    afterEach(() => {
        sessionStorage.clear();
        localStorage.clear();
    });

    it('records only the EpicStaff pages shown at a new address for "Back to EpicStaff"', async () => {
        const router = TestBed.inject(Router);
        const returnUrl = TestBed.inject(AppReturnUrlService);
        expect(returnUrl.url()).toBe('/chat-bindings/all');

        await harness.navigateByUrl('/agents?tab=1');
        expect(returnUrl.url()).toBe('/agents?tab=1');

        // Apps and pages outside the layout are not recorded.
        await harness.navigateByUrl('/plugins/asg/projects');
        await harness.navigateByUrl('/plugin-choose-org?continue=%2Fauthorize');
        expect(returnUrl.url()).toBe('/agents?tab=1');

        // An organization switch in an app: a hidden visit to My Profile reloads the page, then the app opens again.
        await harness.navigateByUrl('/plugins/asg/projects');
        await router.navigateByUrl('/profile', { skipLocationChange: true });
        await router.navigateByUrl('/plugins/asg');
        harness.detectChanges();

        expect(returnUrl.url()).toBe('/agents?tab=1');
    });

    it('does not record the page it opens with when that page is shown without changing the address', async () => {
        const returnUrl = TestBed.inject(AppReturnUrlService);
        await harness.navigateByUrl('/plugin-choose-org');

        // A refused request's reload from a page out of this layout: the layout opens on the hidden visit.
        await TestBed.inject(Router).navigateByUrl('/profile', { skipLocationChange: true });
        harness.detectChanges();

        expect(returnUrl.url()).toBe('/chat-bindings/all');
    });
});
