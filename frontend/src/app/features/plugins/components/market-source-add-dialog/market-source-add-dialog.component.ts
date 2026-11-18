import { DialogRef } from '@angular/cdk/dialog';
import {
    afterNextRender,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    inject,
    Injector,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { filter, finalize } from 'rxjs';

import { MarketSource, MarketSourcePreview } from '../../models/market.model';
import { PluginErrorView } from '../../models/plugin-error.model';
import { MarketSourcesApiService } from '../../services/market-sources-api.service';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';

/** The dialog's title element; pass it as `ariaLabelledBy` when opening the dialog. */
export const MARKET_SOURCE_ADD_DIALOG_TITLE_ID = 'market-source-add-dialog-title';

/**
 * Adds a market source in two steps. First the address: EpicStaff reads the market and saves nothing. Then who the
 * market says it is and the fingerprint of the key that signed it, for the SuperAdmin to compare with the one the
 * market publishes; only Add source creates the source, with the URL and key exactly as previewed. A private market
 * (read token) cannot be added: EpicStaff cannot send a token yet, so every sync would fail. Enter checks the address
 * but never adds: trusting a key takes a deliberate click. Focus follows the step: to the fingerprint once the market
 * is read, back to the address on Back. A refusal keeps the dialog open with the reason. A click outside does not close
 * it; Escape, Cancel and the close button do, except while a request is under way.
 */
@Component({
    selector: 'app-market-source-add-dialog',
    imports: [MatTooltip, AppSvgIconComponent, ButtonComponent, EnterSubmitDirective, ReactiveFormsModule],
    templateUrl: './market-source-add-dialog.component.html',
    styleUrl: './market-source-add-dialog.component.scss',
})
export class MarketSourceAddDialogComponent {
    private readonly fingerprintSection = viewChild<ElementRef<HTMLElement>>('fingerprintSection');
    private readonly urlInput = viewChild<ElementRef<HTMLInputElement>>('urlInput');

    /** Set once the market was read: the dialog then shows the fingerprint step. */
    protected readonly preview = signal<MarketSourcePreview | null>(null);
    protected readonly isBusy = signal(false);
    protected readonly error = signal<PluginErrorView | null>(null);
    protected readonly canCheck = computed(() => this.typedUrl().trim() !== '' && !this.isBusy());
    /** A market that only a holder of its read token may read. */
    protected readonly isPrivate = computed(() => this.preview()?.access === 'token');
    protected readonly canAdd = computed(() => this.preview() !== null && !this.isPrivate() && !this.isBusy());
    /** Why Add source is off for a private market; nothing otherwise, so the button keeps its default tooltip. */
    protected readonly addDisabledReason = computed(() =>
        this.isPrivate() ? "EpicStaff can't read private markets yet." : undefined
    );
    /** Enter submits only the address step. */
    protected readonly isEnterDisabled = computed(() => this.preview() !== null || this.isBusy());

    protected readonly titleId = MARKET_SOURCE_ADD_DIALOG_TITLE_ID;
    protected readonly urlControl = new FormControl('', { nonNullable: true });

    private readonly dialogRef = inject<DialogRef<MarketSource>>(DialogRef);
    private readonly api = inject(MarketSourcesApiService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly injector = inject(Injector);
    private readonly typedUrl = toSignal(this.urlControl.valueChanges, { initialValue: '' });

    constructor() {
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed()
            )
            .subscribe(() => this.close());
    }

    protected checkMarket(): void {
        const url = this.typedUrl().trim();
        if (!url || this.isBusy()) return;
        this.isBusy.set(true);
        this.error.set(null);
        this.api
            .previewSource(url)
            .pipe(
                finalize(() => this.isBusy.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (preview) => {
                    this.preview.set(preview);
                    this.focusOnceRendered(this.fingerprintSection);
                },
                error: (error: unknown) => this.error.set(toPluginErrorView(error, "Couldn't read the market.")),
            });
    }

    /** Back to the address, which stays as typed; the preview is dropped, so adding needs a new check. */
    protected back(): void {
        if (this.isBusy()) return;
        this.preview.set(null);
        this.error.set(null);
        this.focusOnceRendered(this.urlInput);
    }

    protected addSource(): void {
        const preview = this.preview();
        if (!preview || !this.canAdd()) return;
        this.isBusy.set(true);
        this.error.set(null);
        this.api
            .createSource({ url: preview.url, public_key: preview.signing_key.public_key })
            .pipe(
                finalize(() => this.isBusy.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => this.dialogRef.close(source),
                error: (error: unknown) => this.error.set(toPluginErrorView(error, "Couldn't add the market.")),
            });
    }

    protected close(): void {
        if (!this.isBusy()) this.dialogRef.close();
    }

    /** The element appears only with the step it belongs to, so it is focused once that step is drawn. */
    private focusOnceRendered(target: () => ElementRef<HTMLElement> | undefined): void {
        afterNextRender(() => target()?.nativeElement.focus(), { injector: this.injector });
    }
}
