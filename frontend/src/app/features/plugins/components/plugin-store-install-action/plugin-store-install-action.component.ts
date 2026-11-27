import { Component, computed, inject, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ButtonComponent } from '@shared/components';

import {
    PluginStoreInstallBlocker,
    PluginStoreInstalled,
    PluginStoreInstallTarget,
} from '../../models/plugin-store.model';
import { PluginStoreInstallFlowService } from '../../services/plugin-store-install-flow.service';
import { pluginStoreInstallBlockerText } from '../../utils/plugin-store-display.util';

/**
 * What a SuperAdmin can do about a Store listing: Install while no plugin of its identifier is on the deployment, a
 * link to the plugin's page while it is uninstalled with its data kept (its page offers Reinstall), and nothing while
 * it is installed from this listing's source (the listing's badge says so). While another source or an upload has the
 * identifier (`blocker`), Install shows but waits, its tooltip saying why: a plugin id comes from one source only.
 * Install waits, keeping the focus, while `blockedReason` says why (it wins over the blocker's own text). A beta
 * version's Install has "This is a beta version" next to it, which also describes the button.
 * Reads the install state of the page's
 * {@link PluginStoreInstallFlowService}; the page runs the install on `installRequested`.
 */
@Component({
    selector: 'app-plugin-store-install-action',
    imports: [ButtonComponent, RouterLink],
    templateUrl: './plugin-store-install-action.component.html',
    styleUrl: './plugin-store-install-action.component.scss',
})
export class PluginStoreInstallActionComponent {
    readonly target = input.required<PluginStoreInstallTarget>();
    readonly installed = input.required<PluginStoreInstalled | null>();
    /** Why the listing cannot be installed at all; `null` while it can. */
    readonly blocker = input<PluginStoreInstallBlocker | null>(null);
    /** Why Install cannot run now, its tooltip; `null` while it can. */
    readonly blockedReason = input<string | null>(null);
    /** The id of a text on the page saying more about why; `null` for none. */
    readonly blockedReasonId = input<string | null>(null);
    /**
     * The page shows why Install waits in full next to it (`blockedReasonId`), so its tooltip leaves that out instead
     * of saying it twice.
     */
    readonly reasonShownNearby = input(false);
    readonly installRequested = output<void>();

    protected readonly isUninstalled = computed(() => this.installed()?.state === 'uninstalling');
    /** Install shows, waiting, for a blocked listing; else only while nothing of its identifier is installed. */
    protected readonly showsInstall = computed(() => this.blocker() !== null || this.installed() === null);
    protected readonly waitReason = computed(() => {
        const blocker = this.blocker();
        return this.blockedReason() ?? (blocker ? pluginStoreInstallBlockerText(blocker) : null);
    });
    /** An empty string shows no tooltip at all; left unset, the button would fall back to showing its own name. */
    protected readonly tooltip = computed(() => {
        const reason = this.waitReason();
        if (reason === null) return this.flow.installTooltip(this.target());
        return this.reasonShownNearby() ? '' : reason;
    });
    protected readonly isBeta = computed(() => this.target().channel === 'beta');
    /** Two sources may list the same plugin, and a page may show several listings: the id names the listing. */
    protected readonly betaNoticeId = computed(
        () => `install-beta-${this.target().source.id}-${this.target().plugin_identifier}`
    );
    protected readonly describedBy = computed(() => {
        const ids = [this.blockedReasonId(), this.isBeta() ? this.betaNoticeId() : null];
        return ids.filter((id) => id !== null).join(' ') || null;
    });
    /** Names the plugin, which the visible "Uninstalled — data kept" leaves out, for the link to its page. */
    protected readonly uninstalledLinkLabel = computed(
        () => `Uninstalled — data kept: open the page of ${this.target().name}`
    );

    protected readonly flow = inject(PluginStoreInstallFlowService);

    protected requestInstall(): void {
        if (this.waitReason() === null) this.installRequested.emit();
    }
}
