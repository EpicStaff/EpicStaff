import { Component, input } from '@angular/core';

import { PluginStoreAccess, PluginStoreOutboundHost } from '../../models/plugin-store.model';

/**
 * What a Store release may do once it runs, in plain words: its access to EpicStaff, the hosts it reaches and whether
 * it has a database of its own. The plugin's page describes the release a source offers with it, the add dialog the
 * one the deployment runs. The market's text is shown as text.
 */
@Component({
    selector: 'app-plugin-store-access-facts',
    templateUrl: './plugin-store-access-facts.component.html',
    styleUrl: './plugin-store-access-facts.component.scss',
})
export class PluginStoreAccessFactsComponent {
    readonly access = input.required<PluginStoreAccess[]>();
    readonly outboundHosts = input.required<PluginStoreOutboundHost[]>();
    readonly usesDatabase = input.required<boolean>();
}
