import {
    AuditDateBoundary,
    AuditDateTimeParts,
    combineAuditDateTime,
    splitAuditDateTime,
} from './audit-date-time.util';

// A zone other than UTC, so a value read on the wrong clock shows; expectations are the UTC instants.
const ZONE = 'America/New_York';

describe('combineAuditDateTime', () => {
    it.each<[string, AuditDateTimeParts, AuditDateBoundary, string, string | null | undefined]>([
        [
            'date-only lower bound starts the day',
            { date: '05.10.2026', time: '' },
            'from',
            ZONE,
            '2026-10-05T04:00:00.000Z',
        ],
        [
            'date-only upper bound ends the day',
            { date: '05.10.2026', time: '' },
            'to',
            ZONE,
            '2026-10-06T03:59:59.999Z',
        ],
        [
            'lower bound at the chosen minute',
            { date: '01.10.2026', time: '09:30' },
            'from',
            ZONE,
            '2026-10-01T13:30:00.000Z',
        ],
        [
            'upper bound includes the chosen minute',
            { date: '05.10.2026', time: '18:00' },
            'to',
            ZONE,
            '2026-10-05T22:00:59.999Z',
        ],
        [
            'typed time read on the display zone clock',
            { date: '05.10.2026', time: '14:30' },
            'from',
            'Asia/Tokyo',
            '2026-10-05T05:30:00.000Z',
        ],
        // Europe/Kyiv starts this day on winter time (+02:00) and ends it on summer time (+03:00).
        [
            'day the clocks change starts on winter time',
            { date: '29.03.2026', time: '' },
            'from',
            'Europe/Kyiv',
            '2026-03-28T22:00:00.000Z',
        ],
        [
            'day the clocks change ends on summer time',
            { date: '29.03.2026', time: '' },
            'to',
            'Europe/Kyiv',
            '2026-03-29T20:59:59.999Z',
        ],
        ['no bound without a date, even with a time', { date: '', time: '10:00' }, 'from', ZONE, null],
        ['incomplete on a half-typed date', { date: '05.10.20', time: '' }, 'from', ZONE, undefined],
        ['incomplete on a day the month lacks', { date: '31.02.2026', time: '' }, 'from', ZONE, undefined],
        ['incomplete on a half-typed time', { date: '05.10.2026', time: '10:' }, 'to', ZONE, undefined],
        ['incomplete on an hour past 23', { date: '05.10.2026', time: '25:00' }, 'to', ZONE, undefined],
    ])('%s', (_case, parts, boundary, zone, expected) => {
        expect(combineAuditDateTime(parts, boundary, zone)).toBe(expected);
    });
});

describe('splitAuditDateTime', () => {
    it.each([
        [ZONE, { date: '05.10.2026', time: '14:30' }],
        ['Asia/Tokyo', { date: '06.10.2026', time: '03:30' }],
    ])('shows a stored bound on the %s clock', (zone, expected) => {
        expect(splitAuditDateTime('2026-10-05T18:30:00.000Z', zone)).toEqual(expected);
    });

    it.each<[AuditDateTimeParts, AuditDateBoundary, AuditDateTimeParts]>([
        [{ date: '05.10.2026', time: '14:30' }, 'from', { date: '05.10.2026', time: '14:30' }],
        [{ date: '05.10.2026', time: '14:30' }, 'to', { date: '05.10.2026', time: '14:30' }],
        [{ date: '05.10.2026', time: '' }, 'to', { date: '05.10.2026', time: '23:59' }],
    ])('shows %j combined as %s as %j', (parts, boundary, expected) => {
        expect(splitAuditDateTime(combineAuditDateTime(parts, boundary, ZONE)!, ZONE)).toEqual(expected);
    });

    it.each([null, 'not a date'])('is empty for %j', (value) => {
        expect(splitAuditDateTime(value, ZONE)).toEqual({ date: '', time: '' });
    });
});
