import { Dialog } from '@angular/cdk/dialog';
import { inject, Injectable } from '@angular/core';
import { dialogShellConfig } from '@shared/components';
import { map, Observable } from 'rxjs';

import {
    MARKET_CA_CERTIFICATES_INPUT_ID,
    MarketCaCertificatesDialogComponent,
    MarketCaCertificatesDialogData,
} from '../components/market-ca-certificates-dialog/market-ca-certificates-dialog.component';
import {
    MarketKeyConfirmDialogComponent,
    MarketKeyConfirmDialogData,
    MarketKeyConfirmDialogResult,
} from '../components/market-key-confirm-dialog/market-key-confirm-dialog.component';
import {
    MARKET_READ_TOKEN_INPUT_ID,
    MarketReadTokenDialogComponent,
    MarketReadTokenDialogData,
} from '../components/market-read-token-dialog/market-read-token-dialog.component';
import { MarketSourceAddDialogComponent } from '../components/market-source-add-dialog/market-source-add-dialog.component';
import {
    PluginGrantDialogComponent,
    PluginGrantDialogData,
} from '../components/plugin-grant-dialog/plugin-grant-dialog.component';
import {
    PluginGrantPurgeTarget,
    PluginPurgeDialogComponent,
    PluginPurgeDialogData,
    PluginPurgeDialogResult,
    PluginPurgeTarget,
} from '../components/plugin-purge-dialog/plugin-purge-dialog.component';
import {
    PluginRestoreDialogComponent,
    PluginRestoreDialogData,
} from '../components/plugin-restore-dialog/plugin-restore-dialog.component';
import {
    PluginReviewDialogComponent,
    PluginReviewDialogData,
    PluginReviewDialogResult,
} from '../components/plugin-review-dialog/plugin-review-dialog.component';
import {
    PluginStoreAddDialogComponent,
    PluginStoreAddDialogData,
} from '../components/plugin-store-add-dialog/plugin-store-add-dialog.component';
import {
    PluginSuspendDialogComponent,
    PluginSuspendDialogData,
} from '../components/plugin-suspend-dialog/plugin-suspend-dialog.component';
import {
    PluginUninstallDialogComponent,
    PluginUninstallDialogData,
} from '../components/plugin-uninstall-dialog/plugin-uninstall-dialog.component';
import { PluginUploadDialogComponent } from '../components/plugin-upload-dialog/plugin-upload-dialog.component';
import { MarketSource } from '../models/market.model';
import { PackageReview, PluginDetail, PluginGrant, PluginRestore } from '../models/plugin-admin.model';
import { PluginStoreOrganization } from '../models/plugin-store.model';

/**
 * Opens the plugin dialogs, the SuperAdmin's and the Store's; each observable emits the dialog's result, or `undefined`
 * when dismissed.
 */
@Injectable({ providedIn: 'root' })
export class PluginDialogsService {
    private readonly dialog = inject(Dialog);

    openUpload(): Observable<PackageReview | undefined> {
        return this.dialog.open<PackageReview>(
            PluginUploadDialogComponent,
            dialogShellConfig({
                disableClose: true,
            })
        ).closed;
    }

    openReview(data: PluginReviewDialogData): Observable<PluginReviewDialogResult | undefined> {
        return this.dialog.open<PluginReviewDialogResult, PluginReviewDialogData>(
            PluginReviewDialogComponent,
            dialogShellConfig({
                disableClose: true,
                data,
            })
        ).closed;
    }

    openGrant(data: PluginGrantDialogData): Observable<PluginGrant | undefined> {
        return this.dialog.open<PluginGrant, PluginGrantDialogData>(
            PluginGrantDialogComponent,
            dialogShellConfig({
                data,
            })
        ).closed;
    }

    /**
     * Emits what the suspend request answered (the grant on the admin pages, the organization's plugin in the Store); a
     * stray click outside does not close it, Escape, Cancel and the close button do.
     */
    openSuspend<Result>(data: PluginSuspendDialogData<Result>): Observable<Result | undefined> {
        return this.dialog.open<Result, PluginSuspendDialogData<Result>>(
            PluginSuspendDialogComponent,
            dialogShellConfig({
                disableClose: true,
                data,
            })
        ).closed;
    }

    /** Emits the plugin as the organization now has it; closes as the suspend dialog does. */
    openAddToOrganization(data: PluginStoreAddDialogData): Observable<PluginStoreOrganization | undefined> {
        return this.dialog.open<PluginStoreOrganization, PluginStoreAddDialogData>(
            PluginStoreAddDialogComponent,
            dialogShellConfig({
                disableClose: true,
                data,
            })
        ).closed;
    }

    /** Emits the uninstalled plugin; closes as the suspend dialog does. */
    openUninstall(data: PluginUninstallDialogData): Observable<PluginDetail | undefined> {
        return this.dialog.open<PluginDetail, PluginUninstallDialogData>(
            PluginUninstallDialogComponent,
            dialogShellConfig({
                disableClose: true,
                data,
            })
        ).closed;
    }

    /** Emits the grant whose data is being deleted; closes as the suspend dialog does. */
    openGrantPurge(data: PluginGrantPurgeTarget): Observable<PluginGrant | undefined> {
        return this.openPurge({ scope: 'grant', ...data }).pipe(
            map((result) => (result?.scope === 'grant' ? result.grant : undefined))
        );
    }

    /** Emits the plugin being deleted; closes as the suspend dialog does. */
    openPluginPurge(data: PluginPurgeTarget): Observable<PluginDetail | undefined> {
        return this.openPurge({ scope: 'plugin', ...data }).pipe(
            map((result) => (result?.scope === 'plugin' ? result.plugin : undefined))
        );
    }

    /** Emits the restore under way; closes as the suspend dialog does. */
    openRestore(data: PluginRestoreDialogData): Observable<PluginRestore | undefined> {
        return this.dialog.open<PluginRestore, PluginRestoreDialogData>(
            PluginRestoreDialogComponent,
            dialogShellConfig({
                disableClose: true,
                data,
            })
        ).closed;
    }

    /** Emits the added market source; closes as the suspend dialog does. */
    openAddMarketSource(): Observable<MarketSource | undefined> {
        return this.dialog.open<MarketSource>(
            MarketSourceAddDialogComponent,
            dialogShellConfig({
                disableClose: true,
            })
        ).closed;
    }

    /** Emits the source once the key is confirmed, or that the list is out of date; closes as the suspend dialog does. */
    openConfirmMarketKey(data: MarketKeyConfirmDialogData): Observable<MarketKeyConfirmDialogResult | undefined> {
        return this.dialog.open<MarketKeyConfirmDialogResult, MarketKeyConfirmDialogData>(
            MarketKeyConfirmDialogComponent,
            dialogShellConfig({ disableClose: true, data })
        ).closed;
    }

    /** Emits the source with its new read token; opens with the focus in the token field, closes as the suspend dialog does. */
    openMarketReadToken(data: MarketReadTokenDialogData): Observable<MarketSource | undefined> {
        return this.dialog.open<MarketSource, MarketReadTokenDialogData>(
            MarketReadTokenDialogComponent,
            dialogShellConfig({
                autoFocus: `#${MARKET_READ_TOKEN_INPUT_ID}`,
                disableClose: true,
                data,
            })
        ).closed;
    }

    /**
     * Emits the source with its new CA certificates; opens with the focus in the certificates field, closes as the
     * suspend dialog does.
     */
    openMarketCaCertificates(data: MarketCaCertificatesDialogData): Observable<MarketSource | undefined> {
        return this.dialog.open<MarketSource, MarketCaCertificatesDialogData>(
            MarketCaCertificatesDialogComponent,
            dialogShellConfig({
                autoFocus: `#${MARKET_CA_CERTIFICATES_INPUT_ID}`,
                disableClose: true,
                data,
            })
        ).closed;
    }

    private openPurge(data: PluginPurgeDialogData): Observable<PluginPurgeDialogResult | undefined> {
        return this.dialog.open<PluginPurgeDialogResult, PluginPurgeDialogData>(
            PluginPurgeDialogComponent,
            dialogShellConfig({
                disableClose: true,
                data,
            })
        ).closed;
    }
}
