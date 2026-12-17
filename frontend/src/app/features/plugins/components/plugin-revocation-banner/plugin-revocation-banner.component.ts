import { DatePipe } from '@angular/common';
import { Component, computed, input, output } from '@angular/core';
import { ButtonComponent } from '@shared/components';

import { MarketChannel } from '../../models/market.model';
import { PluginMarketRevocation } from '../../models/plugin-admin.model';

/**
 * The plugin page's warning that the market revoked the version the plugin runs: by which market and why (the market's
 * own words, as text), when, and what the market recommends instead. It stays while the revocation applies; it cannot
 * be dismissed. EpicStaff never suspends the plugin for it, so it offers what a SuperAdmin can do, each through the
 * page's existing flow: review the update the source offers, suspend the plugin in organizations (in the grants
 * table), or uninstall it when the plugin allows that.
 */
@Component({
    selector: 'app-plugin-revocation-banner',
    imports: [ButtonComponent, DatePipe],
    templateUrl: './plugin-revocation-banner.component.html',
    styleUrl: './plugin-revocation-banner.component.scss',
})
export class PluginRevocationBannerComponent {
    readonly revocation = input.required<PluginMarketRevocation>();
    readonly pluginName = input.required<string>();
    /** The version "Review update" downloads from the bound source; `null` when the source offers none. */
    readonly updateVersion = input<string | null>(null);
    /** The channel of that version: a beta one says so on the button, before it is downloaded. */
    readonly updateChannel = input<MarketChannel>('stable');
    /** The id of the text that says why "Review update" waits; `null` while it can run. */
    readonly updateBlockedBy = input<string | null>(null);
    /** The update is downloading. */
    readonly downloading = input(false);
    /** The plugin is granted to organizations, where it can be suspended. */
    readonly canSuspend = input(false);
    /** The plugin's allowed actions include uninstalling it. */
    readonly canUninstall = input(false);
    /** A header action is under way; Uninstall waits. */
    readonly busy = input(false);
    readonly reviewUpdate = output<void>();
    readonly suspendInOrganizations = output<void>();
    readonly uninstall = output<void>();

    /** What the plugin can still become: the replacement the market names, or why it cannot be updated. */
    protected readonly outlook = computed(() => outlookText(this.revocation()));
    /** "Review update" is offered: the source is there and offers a newer version that is not revoked. */
    protected readonly offersUpdate = computed(
        () => this.updateVersion() !== null && !this.revocation().source_removed
    );
    protected readonly updateLabel = computed(() =>
        this.downloading()
            ? 'Downloading…'
            : `Review update to ${this.updateVersion()}${this.updateChannel() === 'beta' ? ' (beta)' : ''}`
    );
    protected readonly hasActions = computed(() => this.offersUpdate() || this.canSuspend() || this.canUninstall());

    protected readonly titleId = 'plugin-revocation-title';
}

function outlookText(revocation: PluginMarketRevocation): string {
    if (revocation.source_removed) return 'Its source was removed, so it cannot be updated.';
    const replacement = revocation.replacement_version;
    if (replacement === null) return 'The market names no replacement.';
    if (revocation.replacement_is_newer === false) {
        return (
            `The market recommends ${replacement}, which is older than the installed version; EpicStaff does not ` +
            'downgrade.'
        );
    }
    return `The market recommends ${replacement}.`;
}
