import { Component } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { RouteTab, RouteTabsComponent } from '@shared/components';

/**
 * `/workspace/plugin-market`: the plugins the market sources list (Store) and the sources themselves (Sources).
 * SuperAdmin only; the route guards it, so each tab is permitted to whoever reaches the page.
 */
@Component({
    selector: 'app-plugin-market-page',
    imports: [RouterOutlet, RouteTabsComponent],
    templateUrl: './plugin-market-page.component.html',
    styleUrl: './plugin-market-page.component.scss',
})
export class PluginMarketPageComponent {
    protected readonly tabs: RouteTab[] = [
        { routerLink: 'store', iconClass: 'ti ti-apps', label: 'Store', isPermitted: () => true },
        { routerLink: 'sources', iconClass: 'ti ti-world-download', label: 'Sources', isPermitted: () => true },
    ];
}
