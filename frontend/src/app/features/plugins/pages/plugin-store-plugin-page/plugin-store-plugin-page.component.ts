import { DatePipe, DOCUMENT, Location } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, input, numberAttribute, signal } from '@angular/core';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import { ButtonComponent, LoadingSpinnerComponent } from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { catchError, of, switchMap, tap } from 'rxjs';

import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { MarketScreenshotsComponent } from '../../components/market-screenshots/market-screenshots.component';
import { PluginBadgeComponent } from '../../components/plugin-badge/plugin-badge.component';
import { PluginIconComponent } from '../../components/plugin-icon/plugin-icon.component';
import { PluginStoreInstallActionComponent } from '../../components/plugin-store-install-action/plugin-store-install-action.component';
import { PluginStoreInstallFeedbackComponent } from '../../components/plugin-store-install-feedback/plugin-store-install-feedback.component';
import { EXPIRED_LISTING_TOOLTIP, MARKET_SOURCES_URL, PLUGIN_STORE_URL } from '../../constants/plugin-store.constants';
import {
    PluginStoreInstallTarget,
    PluginStorePlugin,
    PluginStoreRelease,
    PluginStoreVersion,
} from '../../models/plugin-store.model';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { PluginStoreInstallFlowService } from '../../services/plugin-store-install-flow.service';
import { MARKET_LINK_REL, MARKET_LINK_TARGET, renderMarketMarkdown } from '../../utils/market-markdown.util';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';
import {
    httpsUrlOrNull,
    pluginStoreInstalledLabel,
    pluginStoreReturnQueryFrom,
    sameOriginUrlOrNull,
} from '../../utils/plugin-store-display.util';

/** A link the plugin page lists; only `https://` addresses make it. */
interface MarketLink {
    readonly label: string;
    readonly url: string;
}

/** A version as the history shows it, its changelog already rendered. */
interface ShownVersion {
    readonly version: PluginStoreVersion;
    readonly changelogHtml: string | null;
}

/**
 * `/plugin-store/:sourceId/:identifier`: one plugin as a source lists it, for anyone in the organization. What it is
 * (description, screenshots), what its installable release asks for in plain words (permissions for people, access
 * to EpicStaff, outbound hosts, a database of its own) with the review's warnings, the market's checks and review and
 * the commit it was built from, its stable versions with their changelogs, what data it sends where, and its links.
 * A SuperAdmin can install it from here, as from the Store, and update it to the newer version its own source offers
 * (the same download and review; the upgrade review then marks what the version adds). While the source's listing has
 * expired, the page says so and both wait for a sync.
 *
 * The market's text is shown as text; its Markdown fields only through `renderMarketMarkdown`; its links only when
 * they are `https://`; its images only from EpicStaff's own origin.
 */
@Component({
    selector: 'app-plugin-store-plugin-page',
    imports: [
        ButtonComponent,
        DatePipe,
        LoadingSpinnerComponent,
        MarketScreenshotsComponent,
        MatTooltip,
        PluginBadgeComponent,
        PluginIconComponent,
        PluginStoreInstallActionComponent,
        PluginStoreInstallFeedbackComponent,
        RouterLink,
        TooltipOnOverflowDirective,
    ],
    providers: [PluginStoreInstallFlowService],
    templateUrl: './plugin-store-plugin-page.component.html',
    styleUrl: './plugin-store-plugin-page.component.scss',
})
export class PluginStorePluginPageComponent {
    /** From the address; not a number when the address is mistyped, which finds nothing. */
    readonly sourceId = input.required({ transform: numberAttribute });
    readonly identifier = input.required<string>();

    protected readonly plugin = signal<PluginStorePlugin | null>(null);
    protected readonly isLoading = signal(true);
    protected readonly isNotFound = signal(false);
    protected readonly loadError = signal<string | null>(null);
    protected readonly iconUrl = computed(() => sameOriginUrlOrNull(this.plugin()?.icon_url, this.origin));
    protected readonly release = computed<PluginStoreRelease | null>(() => this.plugin()?.release ?? null);
    protected readonly installedLabel = computed(() => {
        const plugin = this.plugin();
        return plugin
            ? pluginStoreInstalledLabel(
                  plugin.source.id,
                  plugin.installable_version ?? plugin.version,
                  plugin.installed
              )
            : null;
    });
    protected readonly isInMyOrg = computed(() => this.plugin()?.organization_status === 'added');
    /** The release Install downloads; `null` while the source has none left to install. */
    protected readonly installTarget = computed<PluginStoreInstallTarget | null>(() => {
        const plugin = this.plugin();
        if (!plugin?.installable_version) return null;
        return {
            source: { id: plugin.source.id, name: plugin.source.name },
            plugin_identifier: plugin.plugin_identifier,
            name: plugin.name,
            version: plugin.installable_version,
        };
    });
    /** The newer version the plugin's own source offers, as a release to download; `null` while there is none. */
    protected readonly updateTarget = computed<PluginStoreInstallTarget | null>(() => {
        const plugin = this.plugin();
        if (!plugin?.update) return null;
        return {
            source: { id: plugin.source.id, name: plugin.source.name },
            plugin_identifier: plugin.plugin_identifier,
            name: plugin.name,
            version: plugin.update.version,
        };
    });
    /**
     * The source's last accepted listing has expired: the page still shows it, but it may be out of date, and installs
     * and updates from the source are refused until it syncs a current one (`update.index_expired` says the same).
     */
    protected readonly isSourceExpired = computed(() => this.plugin()?.source.index_expired ?? false);
    /** Install and Update wait for a sync while the listing has expired; the notice says why. */
    protected readonly blockedReasonId = computed(() => (this.isSourceExpired() ? this.expiredNoticeId : null));
    protected readonly canInstall = computed(() => this.permissions.isSuperadmin);
    protected readonly publisherUrl = computed(() => httpsUrlOrNull(this.plugin()?.publisher.url));
    protected readonly descriptionHtml = computed(() => markdownOrNull(this.plugin()?.description));
    protected readonly dataDisclosureHtml = computed(() => markdownOrNull(this.plugin()?.data_disclosure));
    protected readonly buildRepositoryUrl = computed(() => httpsUrlOrNull(this.release()?.build_source?.repository));
    protected readonly versions = computed<ShownVersion[]>(() =>
        (this.plugin()?.versions ?? []).map((version) => ({
            version,
            changelogHtml: markdownOrNull(version.changelog),
        }))
    );
    protected readonly links = computed<MarketLink[]>(() => {
        const plugin = this.plugin();
        if (!plugin) return [];
        const candidates: [string, string | null][] = [
            ['Homepage', plugin.homepage],
            ['Support', plugin.support_url],
            ['Privacy policy', plugin.privacy_policy_url],
            ['Source code', plugin.repository],
            ['Publisher', plugin.publisher.url],
            [`${plugin.source.name} (market source)`, plugin.source.homepage],
        ];
        return candidates.flatMap(([label, url]) => {
            const safeUrl = httpsUrlOrNull(url);
            return safeUrl ? [{ label, url: safeUrl }] : [];
        });
    });
    private readonly reloads = signal(0);
    private readonly request = computed(() => ({
        sourceId: this.sourceId(),
        identifier: this.identifier(),
        // Whether the plugin is in "my organization" depends on the organization worked in.
        organization: this.activeOrgId(),
        reload: this.reloads(),
    }));

    protected readonly storeUrl = PLUGIN_STORE_URL;
    /** The Store's search, filters and page when a card there opened this page, so the way back finds them again. */
    protected readonly storeQuery = pluginStoreReturnQueryFrom(inject(Location).getState());
    protected readonly marketSourcesUrl = MARKET_SOURCES_URL;
    protected readonly expiredNoticeId = 'store-plugin-listing-expired';
    protected readonly expiredTooltip = EXPIRED_LISTING_TOOLTIP;
    protected readonly linkTarget = MARKET_LINK_TARGET;
    protected readonly linkRel = MARKET_LINK_REL;
    protected readonly flow = inject(PluginStoreInstallFlowService);

    private readonly permissions = inject(PermissionsService);
    private readonly storeApi = inject(PluginStoreApiService);
    private readonly activeOrgId = inject(ActiveOrgService).activeOrgId;
    private readonly origin = inject(DOCUMENT).location.origin;

    constructor() {
        toObservable(this.request)
            .pipe(
                tap(() => {
                    this.isLoading.set(true);
                    this.isNotFound.set(false);
                    this.loadError.set(null);
                }),
                switchMap(({ sourceId, identifier }) => {
                    if (!Number.isInteger(sourceId)) return of(null).pipe(tap(() => this.showNotFound()));
                    return this.storeApi.plugin(sourceId, identifier).pipe(
                        catchError((error: unknown) => {
                            if (error instanceof HttpErrorResponse && error.status === 404) {
                                this.showNotFound();
                            } else {
                                this.plugin.set(null);
                                this.loadError.set(toPluginErrorView(error, "Couldn't load this plugin.").message);
                            }
                            return of(null);
                        })
                    );
                }),
                tap(() => this.isLoading.set(false)),
                takeUntilDestroyed()
            )
            .subscribe((plugin) => {
                if (plugin) this.plugin.set(plugin);
            });
    }

    protected retry(): void {
        this.reload();
    }

    /** Install and Update both: neither runs while the source's listing has expired. */
    protected install(target: PluginStoreInstallTarget): void {
        if (this.isSourceExpired()) return;
        this.flow.install(target, () => this.reload());
    }

    protected reviewLabel(release: PluginStoreRelease): string | null {
        if (!release.review) return null;
        return release.review.mode === 'human' ? 'Reviewed by a person' : 'Reviewed automatically';
    }

    protected checksLabel(release: PluginStoreRelease): string {
        if (!release.checks) return 'Not reported';
        return release.checks.passed ? 'Passed' : 'Failed';
    }

    private reload(): void {
        this.reloads.update((count) => count + 1);
    }

    private showNotFound(): void {
        this.plugin.set(null);
        this.isNotFound.set(true);
    }
}

function markdownOrNull(markdown: string | null | undefined): string | null {
    return markdown ? renderMarketMarkdown(markdown) : null;
}
