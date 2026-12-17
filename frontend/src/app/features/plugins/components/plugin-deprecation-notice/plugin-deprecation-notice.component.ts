import { Component, computed, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { TooltipOnOverflowDirective } from '@shared/directives';

import { PluginMarketDeprecation } from '../../models/plugin-admin.model';

/**
 * "Version 0.1.0 is deprecated by Acme market: <message>": the market says not to install the version the plugin runs.
 * Advisory only, so it offers no action. The version, the market's name and its message are shown as text, never as
 * markup or a link. `compact` keeps it to one line, for a table row; the rest shows in its tooltip once cut.
 */
@Component({
    selector: 'app-plugin-deprecation-notice',
    imports: [MatTooltip, TooltipOnOverflowDirective],
    templateUrl: './plugin-deprecation-notice.component.html',
    styleUrl: './plugin-deprecation-notice.component.scss',
})
export class PluginDeprecationNoticeComponent {
    readonly deprecation = input.required<PluginMarketDeprecation>();
    readonly compact = input(false);

    protected readonly text = computed(() => {
        const deprecation = this.deprecation();
        return `Version ${deprecation.version} is deprecated by ${deprecation.market_name}: ${deprecation.message}`;
    });
}
