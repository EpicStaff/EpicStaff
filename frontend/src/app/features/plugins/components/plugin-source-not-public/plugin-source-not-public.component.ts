import { Component, computed, input } from '@angular/core';

import { PluginSourceVisibility } from '../../models/plugin-admin.model';
import { PluginBadgeComponent } from '../plugin-badge/plugin-badge.component';

/**
 * Under where a release was built from: a "Source not public" badge and what it means, for a release built from a
 * private repository. Nothing for a public one, nor when the market does not say.
 */
@Component({
    selector: 'app-plugin-source-not-public',
    imports: [PluginBadgeComponent],
    templateUrl: './plugin-source-not-public.component.html',
    styleUrl: './plugin-source-not-public.component.scss',
})
export class PluginSourceNotPublicComponent {
    /** `undefined` when the market omits it, as an older market does. */
    readonly visibility = input<PluginSourceVisibility | null | undefined>(null);

    protected readonly isPrivate = computed(() => this.visibility() === 'private');
}
