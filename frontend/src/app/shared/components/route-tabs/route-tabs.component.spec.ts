import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { RouteTabsComponent } from './route-tabs.component';
import { RouteTab } from './route-tabs.interface';

function renderTabs(tabs: RouteTab[]): HTMLAnchorElement[] {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(RouteTabsComponent);
    fixture.componentRef.setInput('tabs', tabs);
    fixture.detectChanges();
    return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLAnchorElement>('a.route-tab'));
}

describe('RouteTabsComponent', () => {
    it('shows only the tabs the user is permitted to see', () => {
        const tabs = renderTabs([
            { routerLink: 'quickstart', label: 'Quickstart', isPermitted: () => true },
            { routerLink: 'secrets', label: 'Secrets', isPermitted: () => false },
        ]);

        expect(tabs.map((tab) => tab.textContent?.trim())).toEqual(['Quickstart']);
    });
});
