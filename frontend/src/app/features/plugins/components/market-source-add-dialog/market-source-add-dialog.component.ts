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
import { AppSvgIconComponent, ButtonComponent, CheckboxComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { filter, finalize } from 'rxjs';

import {
    MarketListedKey,
    MarketNetworkAccessRequest,
    MarketSource,
    MarketSourcePreview,
} from '../../models/market.model';
import { PluginErrorView } from '../../models/plugin-error.model';
import { MarketSourcesApiService } from '../../services/market-sources-api.service';
import { caCertificatesProblemOf } from '../../utils/market-ca-certificate.util';
import { watchReadTokenField } from '../../utils/market-read-token.util';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';
import { MarketCaCertificatesFieldComponent } from '../market-ca-certificates-field/market-ca-certificates-field.component';
import { MarketReadTokenFieldComponent } from '../market-read-token-field/market-read-token-field.component';

/** The dialog's title element; pass it as `ariaLabelledBy` when opening the dialog. */
export const MARKET_SOURCE_ADD_DIALOG_TITLE_ID = 'market-source-add-dialog-title';

const NETWORK_HINT_ID = 'market-source-network-hint';
const NETWORK_PROBLEM_ID = 'market-source-network-problem';

/** The other keys a previewed market lists, which adding it proposes for confirmation. */
interface MarketKeyNotice {
    /** Short: the notice's accessible name. */
    title: string;
    lead: string;
    keys: MarketListedKey[];
}

/**
 * Adds a market source in two steps. First the address: EpicStaff reads the market and saves nothing. Then who the
 * market says it is and the fingerprint of the key that signed it, for the SuperAdmin to compare with the one the
 * market publishes; only Add source creates the source, with the URL and key exactly as previewed. Any other key the
 * market lists is named there too: adding the source proposes it, and the SuperAdmin confirms it later, one by one.
 *
 * A private market needs its read token. The field for it opens on request, when the market refuses the check
 * (`market_access_denied`), or when the market says it is private; then Add source waits for it. The token is sent with
 * the check and with Add source, never kept outside the form control, and cleared when the dialog closes.
 *
 * A market on the company's internal network is marked so on the address step, with the CA certificates that sign its
 * HTTPS certificate when they are not public ones; the check and Add source both send them, so the source is added as
 * it was checked. Unmarking it drops the certificates typed. The server refuses the mark while its administrator has not
 * allowed such markets, which the dialog says at the checkbox, and names what is wrong with the certificates under them.
 *
 * Enter checks the address but never adds: trusting a key takes a deliberate click. Focus follows the step: to the
 * fingerprint once the market is read, to the token field when the market asks for one, back to the address on Back. A
 * refusal keeps the dialog open with the reason. A click outside does not close it; Escape, Cancel and the close button
 * do, except while a request is under way.
 */
@Component({
    selector: 'app-market-source-add-dialog',
    imports: [
        MatTooltip,
        AppSvgIconComponent,
        ButtonComponent,
        CheckboxComponent,
        EnterSubmitDirective,
        MarketCaCertificatesFieldComponent,
        MarketReadTokenFieldComponent,
        ReactiveFormsModule,
    ],
    templateUrl: './market-source-add-dialog.component.html',
    styleUrl: './market-source-add-dialog.component.scss',
})
export class MarketSourceAddDialogComponent {
    private readonly fingerprintSection = viewChild<ElementRef<HTMLElement>>('fingerprintSection');
    private readonly urlInput = viewChild<ElementRef<HTMLInputElement>>('urlInput');
    private readonly tokenField = viewChild(MarketReadTokenFieldComponent);
    private readonly certificatesField = viewChild(MarketCaCertificatesFieldComponent);

    /** Set once the market was read: the dialog then shows the fingerprint step. */
    protected readonly preview = signal<MarketSourcePreview | null>(null);
    protected readonly isBusy = signal(false);
    protected readonly error = signal<PluginErrorView | null>(null);
    protected readonly isTokenFieldShown = signal(false);
    /** Why the server refused to reach a market on the internal network; shown at the checkbox. */
    protected readonly networkProblem = signal<string | null>(null);
    /** What the server found wrong with the CA certificates; shown under them. */
    protected readonly certificatesProblem = signal<string | null>(null);
    /** The checkbox is described by its hint and, once the server refused the mark, by why. */
    protected readonly networkDescribedBy = computed(() =>
        this.networkProblem() ? `${NETWORK_HINT_ID} ${NETWORK_PROBLEM_ID}` : NETWORK_HINT_ID
    );
    /** The market refused a request for want of a valid read token: nothing more is sent without one. */
    private readonly hasDeniedAccess = signal(false);
    protected readonly canCheck = computed(
        () => this.typedUrl().trim() !== '' && !this.isBusy() && this.tokenState().problem === null
    );
    /** The market says only a holder of its read token may read it. */
    protected readonly isPrivate = computed(() => this.preview()?.access === 'token');
    /** Why Add source waits; `null` while it can run. */
    protected readonly addBlockedReason = computed(() => {
        const needsToken = this.isPrivate() || this.hasDeniedAccess();
        if (needsToken && !this.tokenState().filled) return "Enter the market's read token first.";
        if (this.tokenState().problem !== null) return 'Fix the read token first.';
        return null;
    });
    protected readonly canAdd = computed(
        () => this.preview() !== null && this.addBlockedReason() === null && !this.isBusy()
    );
    protected readonly keyNotice = computed(() => {
        const preview = this.preview();
        return preview ? toKeyNotice(preview) : null;
    });
    /** Enter submits only the address step. */
    protected readonly isEnterDisabled = computed(() => this.preview() !== null || this.isBusy());

    protected readonly titleId = MARKET_SOURCE_ADD_DIALOG_TITLE_ID;
    protected readonly networkHintId = NETWORK_HINT_ID;
    protected readonly networkProblemId = NETWORK_PROBLEM_ID;
    protected readonly tokenHint =
        "The token the market's operator gave this deployment. EpicStaff stores it encrypted and never shows it again.";
    protected readonly urlControl = new FormControl('', { nonNullable: true });
    protected readonly tokenControl = new FormControl('', { nonNullable: true });
    protected readonly tokenState = watchReadTokenField(this.tokenControl);
    protected readonly internalNetworkControl = new FormControl(false, { nonNullable: true });
    protected readonly certificatesControl = new FormControl('', { nonNullable: true });
    protected readonly isInternalNetwork = toSignal(this.internalNetworkControl.valueChanges, { initialValue: false });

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
        // Certificates are trusted only for a market on the internal network: unmarking it drops them.
        this.internalNetworkControl.valueChanges.pipe(takeUntilDestroyed()).subscribe((internal) => {
            this.networkProblem.set(null);
            if (internal) return;
            this.certificatesControl.reset();
            this.certificatesProblem.set(null);
        });
        this.certificatesControl.valueChanges
            .pipe(takeUntilDestroyed())
            .subscribe(() => this.certificatesProblem.set(null));
    }

    protected checkMarket(): void {
        const url = this.typedUrl().trim();
        if (!url || !this.canCheck()) return;
        const readToken = this.typedToken();
        this.isBusy.set(true);
        this.clearErrors();
        this.api
            .previewSource({ url, ...(readToken ? { read_token: readToken } : {}), ...this.networkAccess() })
            .pipe(
                finalize(() => this.isBusy.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (preview) => {
                    this.preview.set(preview);
                    if (preview.access === 'token') this.isTokenFieldShown.set(true);
                    this.focusOnceRendered(() => this.fingerprintSection()?.nativeElement);
                },
                error: (error: unknown) => this.showRefusal(error, "Couldn't read the market."),
            });
    }

    /** Opens the read token field, which then stays for the rest of the dialog, and puts the focus in it. */
    protected showTokenField(): void {
        this.isTokenFieldShown.set(true);
        this.focusOnceRendered(() => this.tokenField());
    }

    /** Back to the address, which stays as typed, as does the token; the preview is dropped, so adding needs a new check. */
    protected back(): void {
        if (this.isBusy()) return;
        this.preview.set(null);
        this.clearErrors();
        this.focusOnceRendered(() => this.urlInput()?.nativeElement);
    }

    protected addSource(): void {
        const preview = this.preview();
        if (!preview || !this.canAdd()) return;
        const readToken = this.typedToken();
        this.isBusy.set(true);
        this.clearErrors();
        this.api
            .createSource({
                url: preview.url,
                public_key: preview.signing_key.public_key,
                ...(readToken ? { read_token: readToken } : {}),
                ...this.networkAccess(),
            })
            .pipe(
                finalize(() => this.isBusy.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (source) => this.closeWith(source),
                error: (error: unknown) => this.showRefusal(error, "Couldn't add the market."),
            });
    }

    protected close(): void {
        if (!this.isBusy()) this.closeWith(undefined);
    }

    /**
     * Says why the market refused; a market that asks for a read token gets the field for it, focused, and needs it.
     * On the address step a refused internal network mark shows at its checkbox and a problem with the certificates
     * under them, where they can be changed, with the focus moved into them so the problem is read out; past it, both
     * show with the other refusals, the problem in its list.
     */
    private showRefusal(error: unknown, fallback: string): void {
        const view = toPluginErrorView(error, fallback);
        if (this.preview() === null) {
            if (view.code === 'market_internal_network_disabled') {
                this.networkProblem.set(view.message);
                return;
            }
            const certificatesProblem = caCertificatesProblemOf(view);
            if (certificatesProblem !== null) {
                this.certificatesProblem.set(certificatesProblem);
                this.focusOnceRendered(() => this.certificatesField());
                return;
            }
        }
        this.error.set(view);
        if (view.code !== 'market_access_denied') return;
        this.hasDeniedAccess.set(true);
        this.showTokenField();
    }

    private clearErrors(): void {
        this.error.set(null);
        this.networkProblem.set(null);
        this.certificatesProblem.set(null);
    }

    /** The mark and the certificates as typed (unmarking empties them), none for a blank field. */
    private networkAccess(): MarketNetworkAccessRequest {
        const certificates = this.certificatesControl.value;
        return {
            internal_network: this.internalNetworkControl.value,
            internal_ca_certificates: certificates.trim() !== '' ? certificates : null,
        };
    }

    /** The token and the certificates are dropped before the dialog goes, whatever it closes with. */
    private closeWith(source: MarketSource | undefined): void {
        this.tokenControl.reset();
        this.certificatesControl.reset();
        this.dialogRef.close(source);
    }

    /** The trimmed token, or `undefined` while none is typed. */
    private typedToken(): string | undefined {
        return this.tokenControl.value.trim() || undefined;
    }

    /** The element appears only with the step it belongs to, so it is focused once that step is drawn. */
    private focusOnceRendered(target: () => { focus(): void } | undefined): void {
        afterNextRender(() => target()?.focus(), { injector: this.injector });
    }
}

function toKeyNotice(preview: MarketSourcePreview): MarketKeyNotice | null {
    const signer = preview.signing_key.public_key;
    const keys = preview.signing_keys.filter((key) => key.public_key !== signer);
    if (keys.length === 0) return null;
    const rotating = preview.signing_keys.some((key) => key.public_key === signer && key.status === 'retiring');
    const one = keys.length === 1;
    if (rotating) {
        return {
            title: one ? 'New key' : 'New keys',
            lead: one
                ? "This market is replacing this key with the key below. After adding, you'll be asked to confirm the " +
                  'new key.'
                : "This market is replacing this key with the keys below. After adding, you'll be asked to confirm " +
                  'each new key.',
            keys,
        };
    }
    return {
        title: one ? 'Another key' : 'Other keys',
        lead: one
            ? "The market also lists the key below. After adding, you'll be asked to confirm it; until then " +
              'EpicStaff trusts only the key above.'
            : "The market also lists the keys below. After adding, you'll be asked to confirm each one; until then " +
              'EpicStaff trusts only the key above.',
        keys,
    };
}
