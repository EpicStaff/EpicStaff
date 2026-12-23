import { Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';

import { PluginStoreInstallFlowService } from '../../services/plugin-store-install-flow.service';

/**
 * What the last install from the Store left to say: the release waiting for review on its page, or why the install
 * was refused (the server's sentence as text, and the problems it listed). Reads the page's
 * {@link PluginStoreInstallFlowService}. The status region that reads out a download stays with the page's toolbar.
 */
@Component({
    selector: 'app-plugin-store-install-feedback',
    imports: [RouterLink],
    templateUrl: './plugin-store-install-feedback.component.html',
    styleUrl: './plugin-store-install-feedback.component.scss',
})
export class PluginStoreInstallFeedbackComponent {
    protected readonly flow = inject(PluginStoreInstallFlowService);
}
