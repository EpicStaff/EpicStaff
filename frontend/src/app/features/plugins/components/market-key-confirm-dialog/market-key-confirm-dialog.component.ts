import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { DatePipe } from '@angular/common';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent } from '@shared/components';
import { filter, finalize } from 'rxjs';

import { MarketProposedKey, MarketSource } from '../../models/market.model';
import { MarketSourcesApiService } from '../../services/market-sources-api.service';
import { endorsementOf } from '../../utils/market-key.util';
import { pluginServerMessage, toPluginErrorView } from '../../utils/plugin-error-message.util';

export interface MarketKeyConfirmDialogData {
    source: MarketSource;
    key: MarketProposedKey;
}

/**
 * `confirmed`: the source as the server answered it. `stale`: the server refused the key as it now stands; reload the
 * list.
 */
export type MarketKeyConfirmDialogResult = { outcome: 'confirmed'; source: MarketSource } | { outcome: 'stale' };

/** The dialog's title element; pass it as `ariaLabelledBy` when opening the dialog. */
export const MARKET_KEY_CONFIRM_DIALOG_TITLE_ID = 'market-key-confirm-dialog-title';

/** What the dialog says for a 409 `market_key_changed` that carries no server message of its own. */
export const MARKET_KEY_NO_LONGER_PROPOSED =
    'The market no longer proposes this key. Reload the list and compare the fingerprint again.';

/**
 * Confirms a key a market proposed: the market, the key id and its full fingerprint, the key that endorsed it (the
 * pinned key that signed the `market.json` listing it) and the full public key that Confirm sends. The endorsement is
 * only the old key's signature, so the dialog says to confirm only a fingerprint the market's operator gave through
 * another channel.
 *
 * The server answers 409 `market_key_changed` when the market no longer proposes the key, and when the source already
 * pins as many keys as EpicStaff checks a market with. Its own message says which, so the dialog shows it; in both
 * cases confirming again cannot succeed, so Confirm gives way to Reload the list.
 *
 * Enter never confirms: trusting a key takes a deliberate click, as when the source was added. A click outside does
 * not close it; Escape, Cancel and the close button do, except while the confirmation is under way.
 */
@Component({
    selector: 'app-market-key-confirm-dialog',
    imports: [MatTooltip, AppSvgIconComponent, ButtonComponent, DatePipe],
    templateUrl: './market-key-confirm-dialog.component.html',
    styleUrl: './market-key-confirm-dialog.component.scss',
})
export class MarketKeyConfirmDialogComponent {
    protected readonly isBusy = signal(false);
    protected readonly error = signal<string | null>(null);
    /** The server refused the key as it now stands (409 `market_key_changed`): confirming it again cannot succeed. */
    protected readonly isStale = signal(false);
    protected readonly canConfirm = computed(() => !this.isBusy() && !this.isStale());

    protected readonly data = inject<MarketKeyConfirmDialogData>(DIALOG_DATA);
    protected readonly titleId = MARKET_KEY_CONFIRM_DIALOG_TITLE_ID;
    /** The pinned key that endorsed the proposal; its fingerprint is `null` when the source no longer pins it. */
    protected readonly endorsement = endorsementOf(this.data.source, this.data.key);

    private readonly dialogRef = inject<DialogRef<MarketKeyConfirmDialogResult>>(DialogRef);
    private readonly api = inject(MarketSourcesApiService);
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed()
            )
            .subscribe(() => this.close());
    }

    protected confirmKey(): void {
        if (!this.canConfirm()) return;
        this.isBusy.set(true);
        this.error.set(null);
        this.api
            .confirmKey(this.data.source.id, this.data.key.public_key)
            .pipe(
                finalize(() => this.isBusy.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => this.dialogRef.close({ outcome: 'confirmed', source }),
                error: (error: unknown) => {
                    const view = toPluginErrorView(error, "Couldn't confirm the key.");
                    if (view.code === 'market_key_changed') {
                        this.isStale.set(true);
                        this.error.set(pluginServerMessage(error) ?? MARKET_KEY_NO_LONGER_PROPOSED);
                    } else {
                        this.error.set(view.message);
                    }
                },
            });
    }

    protected reloadList(): void {
        this.dialogRef.close({ outcome: 'stale' });
    }

    protected close(): void {
        if (!this.isBusy()) this.dialogRef.close();
    }
}
