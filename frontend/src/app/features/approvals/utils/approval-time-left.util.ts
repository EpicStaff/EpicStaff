const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

/**
 * Time left until `expiresAt`, short, rounded down: "2d 4h", "2d", "4h", "25m"; "<1m" in the last minute and once
 * it is due (the request moves to Closed when the backend times it out). Empty without a usable time.
 */
export function approvalTimeLeft(expiresAt: string, now: number): string {
    const expires = Date.parse(expiresAt);
    if (Number.isNaN(expires)) return '';
    const left = expires - now;
    if (left < MINUTE_MS) return '<1m';
    const days = Math.floor(left / DAY_MS);
    const hours = Math.floor((left % DAY_MS) / HOUR_MS);
    if (days > 0) return hours > 0 ? `${days}d ${hours}h` : `${days}d`;
    if (hours > 0) return `${hours}h`;
    return `${Math.floor(left / MINUTE_MS)}m`;
}
