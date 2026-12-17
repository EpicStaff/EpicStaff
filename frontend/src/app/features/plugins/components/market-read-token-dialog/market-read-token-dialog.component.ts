import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { DatePipe } from '@angular/common';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { filter, finalize } from 'rxjs';

import { MarketSource } from '../../models/market.model';
import { MarketSourcesApiService } from '../../services/market-sources-api.service';
import { watchReadTokenField } from '../../utils/market-read-token.util';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';
import { MarketReadTokenFieldComponent } from '../market-read-token-field/market-read-token-field.component';

export interface MarketReadTokenDialogData {
    source: MarketSource;
}

/** The dialog's title element; pass it as `ariaLabelledBy` when opening the dialog. */
export const MARKET_READ_TOKEN_DIALOG_TITLE_ID = 'market-read-token-dialog-title';

/** The token input; pass `#<id>` as `autoFocus` when opening the dialog, so typing can start at once. */
export const MARKET_READ_TOKEN_INPUT_ID = 'market-read-token-value';

/**
 * Adds a read token to a market source, or replaces the one it has. The token is write-only: the dialog shows only the
 * last 4 characters of the current one, and the new one stays in the form control, which is cleared once the request
 * ends, whatever the answer. Saving queues a sync, so the dialog closes with the source as the server answered it.
 * Enter saves. A click outside does not close it; Escape, Cancel and the close button do, except while saving.
 */
@Component({
    selector: 'app-market-read-token-dialog',
    imports: [
        MatTooltip,
        AppSvgIconComponent,
        ButtonComponent,
        DatePipe,
        EnterSubmitDirective,
        MarketReadTokenFieldComponent,
    ],
    templateUrl: './market-read-token-dialog.component.html',
    styleUrl: './market-read-token-dialog.component.scss',
})
export class MarketReadTokenDialogComponent {
    protected readonly isBusy = signal(false);
    protected readonly error = signal<string | null>(null);
    protected readonly canSave = computed(
        () => this.tokenState().filled && this.tokenState().problem === null && !this.isBusy()
    );

    protected readonly data = inject<MarketReadTokenDialogData>(DIALOG_DATA);
    protected readonly current = this.data.source.read_token;
    protected readonly titleId = MARKET_READ_TOKEN_DIALOG_TITLE_ID;
    protected readonly inputId = MARKET_READ_TOKEN_INPUT_ID;
    protected readonly title = this.current.configured
        ? `Replace the read token of ${this.data.source.name}`
        : `Add a read token to ${this.data.source.name}`;
    protected readonly saveLabel = this.current.configured ? 'Replace token' : 'Add token';
    protected readonly tokenControl = new FormControl('', { nonNullable: true });
    protected readonly tokenState = watchReadTokenField(this.tokenControl);
    protected readonly tokenHint =
        "The token the market's operator gave this deployment. EpicStaff stores it encrypted and never shows it again.";

    private readonly dialogRef = inject<DialogRef<MarketSource>>(DialogRef);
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

    protected save(): void {
        if (!this.canSave()) return;
        this.isBusy.set(true);
        this.error.set(null);
        this.api
            .setReadToken(this.data.source.id, this.tokenControl.value.trim())
            .pipe(
                finalize(() => {
                    this.tokenControl.reset();
                    this.isBusy.set(false);
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => this.dialogRef.close(source),
                error: (error: unknown) =>
                    this.error.set(toPluginErrorView(error, "Couldn't save the read token.").message),
            });
    }

    protected close(): void {
        if (this.isBusy()) return;
        this.tokenControl.reset();
        this.dialogRef.close();
    }
}
