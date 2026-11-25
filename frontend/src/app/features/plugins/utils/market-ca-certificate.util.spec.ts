import { caCertificateExpiry, shortFingerprint } from './market-ca-certificate.util';

const NOW = Date.UTC(2026, 10, 25, 12, 0);
const HOUR_MS = 60 * 60_000;
const DAY_MS = 24 * HOUR_MS;

describe('caCertificateExpiry', () => {
    it.each<[string, number, ReturnType<typeof caCertificateExpiry>]>([
        ['ended a day ago', -DAY_MS, { state: 'expired', daysLeft: 0 }],
        ['ends this instant', 0, { state: 'expired', daysLeft: 0 }],
        ['ends in an hour', HOUR_MS, { state: 'expiring', daysLeft: 1 }],
        ['ends in 29 days', 29 * DAY_MS, { state: 'expiring', daysLeft: 29 }],
        ['ends in 29 days and an hour', 29 * DAY_MS + HOUR_MS, { state: 'expiring', daysLeft: 30 }],
        ['ends in 30 days', 30 * DAY_MS, { state: 'valid', daysLeft: 30 }],
        ['ends in a year', 365 * DAY_MS, { state: 'valid', daysLeft: 365 }],
    ])('a certificate that %s', (_case, offset, expected) => {
        expect(caCertificateExpiry(new Date(NOW + offset).toISOString(), NOW)).toEqual(expected);
    });
});

describe('shortFingerprint', () => {
    it('keeps the first and last 8 characters of a SHA-256 fingerprint', () => {
        expect(shortFingerprint('3f2a9c1d' + '0'.repeat(48) + '77b0e412')).toBe('3f2a9c1d…77b0e412');
    });

    it('keeps a short value whole', () => {
        expect(shortFingerprint('3f2a9c1d77b0e412')).toBe('3f2a9c1d77b0e412');
    });
});
