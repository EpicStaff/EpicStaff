import { Dialog } from '@angular/cdk/dialog';
import { inject, Injectable } from '@angular/core';
import { map, Observable } from 'rxjs';

import {
    MARKET_CA_CERTIFICATES_DIALOG_TITLE_ID,
    MARKET_CA_CERTIFICATES_INPUT_ID,
    MarketCaCertificatesDialogComponent,
    MarketCaCertificatesDialogData,
} from '../components/market-ca-certificates-dialog/market-ca-certificates-dialog.component';
import {
    MARKET_KEY_CONFIRM_DIALOG_TITLE_ID,
    MarketKeyConfirmDialogComponent,
    MarketKeyConfirmDialogData,
    MarketKeyConfirmDialogResult,
} from '../components/market-key-confirm-dialog/market-key-confirm-dialog.component';
import {
    MARKET_READ_TOKEN_DIALOG_TITLE_ID,
    MARKET_READ_TOKEN_INPUT_ID,
    MarketReadTokenDialogComponent,
    MarketReadTokenDialogData,
} from '../components/market-read-token-dialog/market-read-token-dialog.component';
import {
    MARKET_SOURCE_ADD_DIALOG_TITLE_ID,
    MarketSourceAddDialogComponent,
} from '../components/market-source-add-dialog/market-source-add-dialog.component';
import {
    PLUGIN_GRANT_DIALOG_TITLE_ID,
    PluginGrantDialogComponent,
    PluginGrantDialogData,
} from '../components/plugin-grant-dialog/plugin-grant-dialog.component';
import {
    PLUGIN_PURGE_DIALOG_TITLE_ID,
    PluginGrantPurgeTarget,
    PluginPurgeDialogComponent,
    PluginPurgeDialogData,
    PluginPurgeDialogResult,
    PluginPurgeTarget,
} from '../components/plugin-purge-dialog/plugin-purge-dialog.component';
import {
    PLUGIN_RESTORE_DIALOG_TITLE_ID,
    PluginRestoreDialogComponent,
    PluginRestoreDialogData,
} from '../components/plugin-restore-dialog/plugin-restore-dialog.component';
import {
    PLUGIN_REVIEW_DIALOG_TITLE_ID,
    PluginReviewDialogComponent,
    PluginReviewDialogData,
    PluginReviewDialogResult,
} from '../components/plugin-review-dialog/plugin-review-dialog.component';
import {
    PLUGIN_STORE_ADD_DIALOG_TITLE_ID,
    PluginStoreAddDialogComponent,
    PluginStoreAddDialogData,
} from '../components/plugin-store-add-dialog/plugin-store-add-dialog.component';
import {
    PLUGIN_SUSPEND_DIALOG_TITLE_ID,
    PluginSuspendDialogComponent,
    PluginSuspendDialogData,
} from '../components/plugin-suspend-dialog/plugin-suspend-dialog.component';
import {
    PLUGIN_UNINSTALL_DIALOG_TITLE_ID,
    PluginUninstallDialogComponent,
    PluginUninstallDialogData,
} from '../components/plugin-uninstall-dialog/plugin-uninstall-dialog.component';
import {
    PLUGIN_UPLOAD_DIALOG_TITLE_ID,
    PluginUploadDialogComponent,
} from '../components/plugin-upload-dialog/plugin-upload-dialog.component';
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
        return this.dialog.open<PackageReview>(PluginUploadDialogComponent, {
            ariaLabelledBy: PLUGIN_UPLOAD_DIALOG_TITLE_ID,
            disableClose: true,
        }).closed;
    }

    openReview(data: PluginReviewDialogData): Observable<PluginReviewDialogResult | undefined> {
        return this.dialog.open<PluginReviewDialogResult, PluginReviewDialogData>(PluginReviewDialogComponent, {
            ariaLabelledBy: PLUGIN_REVIEW_DIALOG_TITLE_ID,
            disableClose: true,
            data,
        }).closed;
    }

    openGrant(data: PluginGrantDialogData): Observable<PluginGrant | undefined> {
        return this.dialog.open<PluginGrant, PluginGrantDialogData>(PluginGrantDialogComponent, {
            ariaLabelledBy: PLUGIN_GRANT_DIALOG_TITLE_ID,
            data,
        }).closed;
    }

    /**
     * Emits what the suspend request answered (the grant on the admin pages, the organization's plugin in the Store); a
     * stray click outside does not close it, Escape, Cancel and the close button do.
     */
    openSuspend<Result>(data: PluginSuspendDialogData<Result>): Observable<Result | undefined> {
        return this.dialog.open<Result, PluginSuspendDialogData<Result>>(PluginSuspendDialogComponent, {
            ariaLabelledBy: PLUGIN_SUSPEND_DIALOG_TITLE_ID,
            disableClose: true,
            data,
        }).closed;
    }

    /** Emits the plugin as the organization now has it; closes as the suspend dialog does. */
    openAddToOrganization(data: PluginStoreAddDialogData): Observable<PluginStoreOrganization | undefined> {
        return this.dialog.open<PluginStoreOrganization, PluginStoreAddDialogData>(PluginStoreAddDialogComponent, {
            ariaLabelledBy: PLUGIN_STORE_ADD_DIALOG_TITLE_ID,
            disableClose: true,
            data,
        }).closed;
    }

    /** Emits the uninstalled plugin; closes as the suspend dialog does. */
    openUninstall(data: PluginUninstallDialogData): Observable<PluginDetail | undefined> {
        return this.dialog.open<PluginDetail, PluginUninstallDialogData>(PluginUninstallDialogComponent, {
            ariaLabelledBy: PLUGIN_UNINSTALL_DIALOG_TITLE_ID,
            disableClose: true,
            data,
        }).closed;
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
        return this.dialog.open<PluginRestore, PluginRestoreDialogData>(PluginRestoreDialogComponent, {
            ariaLabelledBy: PLUGIN_RESTORE_DIALOG_TITLE_ID,
            disableClose: true,
            data,
        }).closed;
    }

    /** Emits the added market source; closes as the suspend dialog does. */
    openAddMarketSource(): Observable<MarketSource | undefined> {
        return this.dialog.open<MarketSource>(MarketSourceAddDialogComponent, {
            ariaLabelledBy: MARKET_SOURCE_ADD_DIALOG_TITLE_ID,
            disableClose: true,
        }).closed;
    }

    /** Emits the source once the key is confirmed, or that the list is out of date; closes as the suspend dialog does. */
    openConfirmMarketKey(data: MarketKeyConfirmDialogData): Observable<MarketKeyConfirmDialogResult | undefined> {
        return this.dialog.open<MarketKeyConfirmDialogResult, MarketKeyConfirmDialogData>(
            MarketKeyConfirmDialogComponent,
            { ariaLabelledBy: MARKET_KEY_CONFIRM_DIALOG_TITLE_ID, disableClose: true, data }
        ).closed;
    }

    /** Emits the source with its new read token; opens with the focus in the token field, closes as the suspend dialog does. */
    openMarketReadToken(data: MarketReadTokenDialogData): Observable<MarketSource | undefined> {
        return this.dialog.open<MarketSource, MarketReadTokenDialogData>(MarketReadTokenDialogComponent, {
            ariaLabelledBy: MARKET_READ_TOKEN_DIALOG_TITLE_ID,
            autoFocus: `#${MARKET_READ_TOKEN_INPUT_ID}`,
            disableClose: true,
            data,
        }).closed;
    }

    /**
     * Emits the source with its new CA certificates; opens with the focus in the certificates field, closes as the
     * suspend dialog does.
     */
    openMarketCaCertificates(data: MarketCaCertificatesDialogData): Observable<MarketSource | undefined> {
        return this.dialog.open<MarketSource, MarketCaCertificatesDialogData>(MarketCaCertificatesDialogComponent, {
            ariaLabelledBy: MARKET_CA_CERTIFICATES_DIALOG_TITLE_ID,
            autoFocus: `#${MARKET_CA_CERTIFICATES_INPUT_ID}`,
            disableClose: true,
            data,
        }).closed;
    }

    private openPurge(data: PluginPurgeDialogData): Observable<PluginPurgeDialogResult | undefined> {
        return this.dialog.open<PluginPurgeDialogResult, PluginPurgeDialogData>(PluginPurgeDialogComponent, {
            ariaLabelledBy: PLUGIN_PURGE_DIALOG_TITLE_ID,
            disableClose: true,
            data,
        }).closed;
    }
}
