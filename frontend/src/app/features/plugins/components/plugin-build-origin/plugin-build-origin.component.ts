import { Component, computed, input } from '@angular/core';

import { PluginBuildOrigin, PluginDeclaredSource } from '../../models/plugin-admin.model';
import { MARKET_LINK_REL, MARKET_LINK_TARGET } from '../../utils/market-markdown.util';
import { PluginBadgeTone } from '../../utils/plugin-display.util';
import { httpsUrlOrNull } from '../../utils/plugin-store-display.util';
import { PluginBadgeComponent } from '../plugin-badge/plugin-badge.component';

interface BuildOriginBadge {
    readonly label: string;
    readonly tone: PluginBadgeTone;
}

const BUILD_ORIGIN_BADGES: Readonly<Record<PluginBuildOrigin, BuildOriginBadge>> = {
    market: { label: 'Built by the market from source', tone: 'neutral' },
    developer: { label: 'Built by the developer', tone: 'warning' },
};

/**
 * Who built a market release, as the market's signed index says: a badge, and for a package the developer built, that
 * the market did not build it and the source the developer declares, marked as not verified. Nothing when the market
 * does not say.
 */
@Component({
    selector: 'app-plugin-build-origin',
    imports: [PluginBadgeComponent],
    templateUrl: './plugin-build-origin.component.html',
    styleUrl: './plugin-build-origin.component.scss',
})
export class PluginBuildOriginComponent {
    /** `null` or `undefined` when the market does not say, as an older market does. */
    readonly build = input<PluginBuildOrigin | null | undefined>(null);
    readonly declaredSource = input<PluginDeclaredSource | null | undefined>(null);

    protected readonly badge = computed(() => {
        const build = this.build();
        return build ? BUILD_ORIGIN_BADGES[build] : null;
    });
    protected readonly isDeveloperBuild = computed(() => this.build() === 'developer');
    /** Linked only when `https://`. The template shows a declared source only under a build by the developer. */
    protected readonly declaredRepositoryUrl = computed(() => httpsUrlOrNull(this.declaredSource()?.repository));

    protected readonly linkTarget = MARKET_LINK_TARGET;
    protected readonly linkRel = MARKET_LINK_REL;
}
