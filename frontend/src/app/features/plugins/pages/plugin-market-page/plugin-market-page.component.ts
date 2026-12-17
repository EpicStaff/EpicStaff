import { Component } from '@angular/core';
import { RouterLink, RouterOutlet } from '@angular/router';
import { RouteTab, RouteTabsComponent } from '@shared/components';

import { PLUGIN_STORE_URL } from '../../constants/plugin-store.constants';

/**
 * `/workspace/plugin-market`: the market sources the deployment reads plugins from (Sources), and the way to the
 * Plugin store, which lists their plugins for everyone in an organization and lives outside the administration.
 * SuperAdmin only; the route guards it, so each tab is permitted to whoever reaches the page.
 */
@Component({
    selector: 'app-plugin-market-page',
    imports: [RouterLink, RouterOutlet, RouteTabsComponent],
    templateUrl: './plugin-market-page.component.html',
    styleUrl: './plugin-market-page.component.scss',
})
export class PluginMarketPageComponent {
    protected readonly tabs: RouteTab[] = [
        { routerLink: 'sources', iconClass: 'ti ti-world-download', label: 'Sources', isPermitted: () => true },
    ];
    protected readonly pluginStoreUrl = PLUGIN_STORE_URL;
}
