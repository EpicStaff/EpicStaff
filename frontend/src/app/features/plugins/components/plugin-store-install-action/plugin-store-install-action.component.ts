import { Component, computed, inject, input, output } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ButtonComponent } from '@shared/components';

import { PluginStoreInstalled, PluginStoreInstallTarget } from '../../models/plugin-store.model';
import { PluginStoreInstallFlowService } from '../../services/plugin-store-install-flow.service';

/**
 * What a SuperAdmin can do about a Store listing: Install while no plugin of its identifier is on the deployment, a
 * link to the plugin's page while it is uninstalled with its data kept (its page offers Reinstall), and nothing while
 * it is installed (the listing's badge says so). Install waits, keeping the focus, while `blockedReason` says why.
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
    /** Why Install cannot run now, its tooltip; `null` while it can. */
    readonly blockedReason = input<string | null>(null);
    /** The id of a text on the page saying more about why; `null` for none. */
    readonly blockedReasonId = input<string | null>(null);
    readonly installRequested = output<void>();

    protected readonly isUninstalled = computed(() => this.installed()?.state === 'uninstalling');
    /** Names the plugin, which the visible "Uninstalled — data kept" leaves out, for the link to its page. */
    protected readonly uninstalledLinkLabel = computed(
        () => `Uninstalled — data kept: open the page of ${this.target().name}`
    );

    protected readonly flow = inject(PluginStoreInstallFlowService);

    protected requestInstall(): void {
        if (this.blockedReason() === null) this.installRequested.emit();
    }
}
