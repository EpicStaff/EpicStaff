import { PluginErrorView } from '../models/plugin-error.model';

/** Where a refusal's `errors[]` names a problem with the CA certificates sent. */
export const CA_CERTIFICATES_FIELD = 'internal_ca_certificates';

/**
 * What a refusal says is wrong with the CA certificates sent (`market_internal_ca_invalid`,
 * `market_internal_ca_refused`): its items whose `attr` is `internal_ca_certificates`, or `null` when it names none.
 */
export function caCertificatesProblemOf(view: PluginErrorView): string | null {
    const problems = view.items.filter((item) => item.attr === CA_CERTIFICATES_FIELD).map((item) => item.detail);
    return problems.length > 0 ? problems.join(' ') : null;
}

/** A CA certificate closer to its expiry than this is flagged, so it can be replaced before the market's syncs fail. */
export const CA_CERTIFICATE_WARNING_DAYS = 30;

const DAY_MS = 24 * 60 * 60_000;

/**
 * How near a CA certificate is to its end. `expired`: it no longer verifies anything. `expiring`: it ends in less than
 * `CA_CERTIFICATE_WARNING_DAYS` days, to the millisecond. `valid`: later than that.
 */
export type CaCertificateExpiryState = 'valid' | 'expiring' | 'expired';

export interface CaCertificateExpiry {
    state: CaCertificateExpiryState;
    /** Whole days left, rounded up, so a certificate ending later today has 1; 0 once expired. */
    daysLeft: number;
}

/** How near the certificate that ends at `expiresAt` (ISO 8601) is to its end, at `now` (epoch milliseconds). */
export function caCertificateExpiry(expiresAt: string, now: number): CaCertificateExpiry {
    const left = new Date(expiresAt).getTime() - now;
    if (left <= 0) return { state: 'expired', daysLeft: 0 };
    return {
        state: left < CA_CERTIFICATE_WARNING_DAYS * DAY_MS ? 'expiring' : 'valid',
        daysLeft: Math.ceil(left / DAY_MS),
    };
}

/** A SHA-256 fingerprint short enough for a table cell: its first and last 8 characters. */
export function shortFingerprint(fingerprint: string): string {
    return fingerprint.length <= 20 ? fingerprint : `${fingerprint.slice(0, 8)}…${fingerprint.slice(-8)}`;
}
