import { LiveAnnouncer } from '@angular/cdk/a11y';
import { computed, DestroyRef, inject, Injectable, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { finalize, switchMap } from 'rxjs';

import { PluginReviewDialogResult } from '../components/plugin-review-dialog/plugin-review-dialog.component';
import { PluginErrorCode, PluginErrorView } from '../models/plugin-error.model';
import { PluginStoreInstallTarget } from '../models/plugin-store.model';
import { toPluginErrorView } from '../utils/plugin-error-message.util';
import { MANAGE_APPS_URL } from './app-navigation.service';
import { PluginDialogsService } from './plugin-dialogs.service';
import { PluginStoreApiService } from './plugin-store-api.service';

/** Why an Install button waits: the downloads run one at a time. */
const ANOTHER_DOWNLOAD_TOOLTIP = 'Another plugin is downloading';

/** Refusals that mean the Store shows something no longer true, so it loads again to show what is. */
const STALE_LISTING_CODES: ReadonlySet<PluginErrorCode> = new Set<PluginErrorCode>([
    'market_listing_not_found',
    'market_listing_changed',
    'market_source_not_found',
    'plugin_identifier_taken',
    'market_release_revoked',
    'market_index_expired',
]);

/**
 * A SuperAdmin's install from the Store, for the page that offers it (provide it in the page's `providers`; it lives
 * and dies with the page, so it holds no state worth clearing on logout).
 *
 * Install downloads the release and opens its review, the same one an upload opens, saying when the release is a beta
 * version; one install runs at a time.
 * Approving it opens the plugin's page in Plugins. Rejecting or closing it tells the page to load again: a closed
 * review leaves the package waiting for review, so the page points to the plugin's page, where it can be reviewed
 * without a new download. A refusal is kept to show; one that means the Store is out of date tells the page too.
 */
@Injectable()
export class PluginStoreInstallFlowService {
    /** The release downloading; `null` while none is. */
    readonly installing = signal<PluginStoreInstallTarget | null>(null);
    /** Why the last install was refused; cleared by the next one. */
    readonly installError = signal<PluginErrorView | null>(null);
    /** The release waiting for review because its review was closed; cleared by the next install. */
    readonly awaitingReview = signal<PluginStoreInstallTarget | null>(null);
    /** Read out by the status region while a package downloads, which can take minutes for a large one. */
    readonly installStatus = computed(() => {
        const target = this.installing();
        return target ? `Downloading ${target.name} ${target.version} from ${target.source.name}…` : '';
    });

    readonly pluginsRoute = MANAGE_APPS_URL;

    private readonly storeApi = inject(PluginStoreApiService);
    private readonly dialogs = inject(PluginDialogsService);
    private readonly router = inject(Router);
    private readonly liveAnnouncer = inject(LiveAnnouncer);
    private readonly destroyRef = inject(DestroyRef);

    isInstalling(target: PluginStoreInstallTarget): boolean {
        const installing = this.installing();
        return installing !== null && installTargetKey(installing) === installTargetKey(target);
    }

    /** The button's name: two sources may list the same plugin, so it names the source too. */
    installLabel(target: PluginStoreInstallTarget): string {
        return this.isInstalling(target)
            ? `Downloading ${target.name}…`
            : `Install ${target.name} ${target.version} from ${target.source.name}`;
    }

    /** Says why the button waits while another release downloads; else none (its label shows). */
    installTooltip(target: PluginStoreInstallTarget): string | undefined {
        return this.installing() !== null && !this.isInstalling(target) ? ANOTHER_DOWNLOAD_TOOLTIP : undefined;
    }

    /**
     * "Downloading…" lasts until the package is stored and its review opens; the review then decides what follows.
     * `storeChanged` runs when what the page shows may no longer be true.
     */
    install(target: PluginStoreInstallTarget, storeChanged: () => void): void {
        if (this.installing()) return;
        this.installing.set(target);
        this.installError.set(null);
        this.awaitingReview.set(null);
        this.storeApi
            .install({
                source_id: target.source.id,
                plugin_identifier: target.plugin_identifier,
                version: target.version,
            })
            .pipe(
                finalize(() => this.installing.set(null)),
                switchMap((review) => this.dialogs.openReview({ review })),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (result) => this.afterReview(target, result, storeChanged),
                error: (error: unknown) => {
                    const view = toPluginErrorView(error, `Couldn't install ${target.name}.`);
                    this.installError.set(view);
                    if (view.code !== null && STALE_LISTING_CODES.has(view.code)) storeChanged();
                },
            });
    }

    /**
     * A rejected package is deleted and a closed review leaves it pending; either way the Store may have changed. The
     * pending one is announced too: the focus returns to the Install button, away from the note that appears.
     */
    private afterReview(
        target: PluginStoreInstallTarget,
        result: PluginReviewDialogResult | undefined,
        storeChanged: () => void
    ): void {
        if (result?.kind === 'approved') {
            void this.router.navigate([MANAGE_APPS_URL, result.plugin.identifier]);
            return;
        }
        if (!result) {
            this.awaitingReview.set(target);
            void this.liveAnnouncer.announce(
                `${target.name} ${target.version} waits for review on its page in Plugins.`,
                'polite'
            );
        }
        storeChanged();
    }
}

/** Two sources may list the same plugin, so a listing is its source and identifier together. */
function installTargetKey(target: PluginStoreInstallTarget): string {
    return `${target.source.id}/${target.plugin_identifier}`;
}
