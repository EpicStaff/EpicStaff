import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { afterNextRender, Component, computed, DestroyRef, inject, Injector, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { filter, finalize } from 'rxjs';

import { MarketSource } from '../../models/market.model';
import { MarketSourcesApiService } from '../../services/market-sources-api.service';
import { caCertificatesProblemOf } from '../../utils/market-ca-certificate.util';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';
import { MarketCaCertificatesFieldComponent } from '../market-ca-certificates-field/market-ca-certificates-field.component';

export interface MarketCaCertificatesDialogData {
    /** A source on the internal network: only such a source may have CA certificates. */
    source: MarketSource;
}

/** The dialog's title element; pass it as `ariaLabelledBy` when opening the dialog. */
export const MARKET_CA_CERTIFICATES_DIALOG_TITLE_ID = 'market-ca-certificates-dialog-title';

/** The certificates field; pass `#<id>` as `autoFocus` when opening the dialog, so pasting can start at once. */
export const MARKET_CA_CERTIFICATES_INPUT_ID = 'market-ca-certificates-value';

/**
 * Gives a market source on the internal network its CA certificates, or replaces the ones it has: saving is the
 * confirmation, and the dialog says first that the new ones replace the current ones. The PEM stays in the form control,
 * cleared once the dialog closes. Saving queues a sync, so the dialog closes with the source as the server answered it.
 * What the server finds wrong with the certificates shows under them, with the focus moved back into them so the problem
 * is read out; any other refusal below the field.
 *
 * Enter in the field starts a new line, as in any text area; Save saves. A click outside does not close the dialog;
 * Escape, Cancel and the close button do, except while saving.
 */
@Component({
    selector: 'app-market-ca-certificates-dialog',
    imports: [
        MatTooltip,
        AppSvgIconComponent,
        ButtonComponent,
        EnterSubmitDirective,
        MarketCaCertificatesFieldComponent,
    ],
    templateUrl: './market-ca-certificates-dialog.component.html',
    styleUrl: './market-ca-certificates-dialog.component.scss',
})
export class MarketCaCertificatesDialogComponent {
    private readonly certificatesField = viewChild.required(MarketCaCertificatesFieldComponent);

    protected readonly isBusy = signal(false);
    protected readonly error = signal<string | null>(null);
    protected readonly problem = signal<string | null>(null);
    protected readonly canSave = computed(() => this.typed().trim() !== '' && !this.isBusy());

    protected readonly data = inject<MarketCaCertificatesDialogData>(DIALOG_DATA);
    protected readonly currentCount = this.data.source.internal_ca_certificates.length;
    protected readonly titleId = MARKET_CA_CERTIFICATES_DIALOG_TITLE_ID;
    protected readonly inputId = MARKET_CA_CERTIFICATES_INPUT_ID;
    protected readonly title =
        this.currentCount > 0
            ? `Replace the CA certificates of ${this.data.source.name}`
            : `Add CA certificates to ${this.data.source.name}`;
    protected readonly replaceNote =
        this.currentCount === 1
            ? 'The new certificates replace the current one.'
            : `The new certificates replace the ${this.currentCount} current ones.`;
    protected readonly saveLabel = this.currentCount > 0 ? 'Replace certificates' : 'Add certificates';
    protected readonly certificatesControl = new FormControl('', { nonNullable: true });

    private readonly dialogRef = inject<DialogRef<MarketSource>>(DialogRef);
    private readonly api = inject(MarketSourcesApiService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly injector = inject(Injector);
    private readonly typed = toSignal(this.certificatesControl.valueChanges, { initialValue: '' });

    constructor() {
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed()
            )
            .subscribe(() => this.close());
        this.certificatesControl.valueChanges.pipe(takeUntilDestroyed()).subscribe(() => this.problem.set(null));
    }

    protected save(): void {
        if (!this.canSave()) return;
        this.isBusy.set(true);
        this.error.set(null);
        this.problem.set(null);
        this.api
            .updateSource(this.data.source.id, { internal_ca_certificates: this.certificatesControl.value })
            .pipe(
                finalize(() => this.isBusy.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => this.closeWith(source),
                error: (error: unknown) => {
                    const view = toPluginErrorView(error, "Couldn't save the CA certificates.");
                    const problem = caCertificatesProblemOf(view);
                    if (problem === null) {
                        this.error.set(view.message);
                        return;
                    }
                    this.problem.set(problem);
                    // Save was disabled while saving, so the focus is lost: back into the field, which reads the problem.
                    afterNextRender(() => this.certificatesField().focus(), { injector: this.injector });
                },
            });
    }

    protected close(): void {
        if (!this.isBusy()) this.closeWith(undefined);
    }

    private closeWith(source: MarketSource | undefined): void {
        this.certificatesControl.reset();
        this.dialogRef.close(source);
    }
}
