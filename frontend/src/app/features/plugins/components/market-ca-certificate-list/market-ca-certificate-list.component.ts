import { DatePipe } from '@angular/common';
import { Component, computed, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { CopyButtonComponent } from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';

import { MarketCaCertificate } from '../../models/market.model';
import {
    caCertificateExpiry,
    CaCertificateExpiryState,
    shortFingerprint,
} from '../../utils/market-ca-certificate.util';

/** A certificate as the list shows it. */
interface CaCertificateView {
    subject: string;
    fingerprint: string;
    shortFingerprint: string;
    copyLabel: string;
    expiresAt: string;
    expiry: CaCertificateExpiryState;
    /** "in 12 days" while `expiring`. */
    daysLeftLabel: string;
}

/**
 * The CA certificates a market source on the internal network trusts: each one's subject, its SHA-256 fingerprint
 * (shortened, with the whole one to copy) and when it expires, flagged once it is less than 30 days away or past.
 */
@Component({
    selector: 'app-market-ca-certificate-list',
    imports: [CopyButtonComponent, DatePipe, MatTooltip, TooltipOnOverflowDirective],
    templateUrl: './market-ca-certificate-list.component.html',
    styleUrl: './market-ca-certificate-list.component.scss',
})
export class MarketCaCertificateListComponent {
    readonly certificates = input.required<MarketCaCertificate[]>();
    /** The time expiry is measured from, in epoch milliseconds; the page moves it on as time passes. */
    readonly now = input.required<number>();

    protected readonly views = computed<CaCertificateView[]>(() =>
        this.certificates().map((certificate) => {
            const expiry = caCertificateExpiry(certificate.expires_at, this.now());
            return {
                subject: certificate.subject,
                fingerprint: certificate.fingerprint_sha256,
                shortFingerprint: shortFingerprint(certificate.fingerprint_sha256),
                copyLabel: `Copy the SHA-256 fingerprint of ${certificate.subject}`,
                expiresAt: certificate.expires_at,
                expiry: expiry.state,
                daysLeftLabel: `in ${expiry.daysLeft} ${expiry.daysLeft === 1 ? 'day' : 'days'}`,
            };
        })
    );
}
