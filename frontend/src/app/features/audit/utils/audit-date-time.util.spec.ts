import {
    AuditDateBoundary,
    AuditDateTimeParts,
    combineAuditDateTime,
    splitAuditDateTime,
} from './audit-date-time.util';

// Expected values are built with local-time Date constructors, so the specs pass in any time zone.
describe('combineAuditDateTime', () => {
    it.each<[string, AuditDateTimeParts, AuditDateBoundary, string | null | undefined]>([
        [
            'date-only lower bound starts the day',
            { date: '05.10.2026', time: '' },
            'from',
            new Date(2026, 9, 5, 0, 0, 0, 0).toISOString(),
        ],
        [
            'date-only upper bound ends the day',
            { date: '05.10.2026', time: '' },
            'to',
            new Date(2026, 9, 5, 23, 59, 59, 999).toISOString(),
        ],
        [
            'lower bound at the chosen minute',
            { date: '01.10.2026', time: '09:30' },
            'from',
            new Date(2026, 9, 1, 9, 30, 0, 0).toISOString(),
        ],
        [
            'upper bound includes the chosen minute',
            { date: '05.10.2026', time: '18:00' },
            'to',
            new Date(2026, 9, 5, 18, 0, 59, 999).toISOString(),
        ],
        ['no bound without a date, even with a time', { date: '', time: '10:00' }, 'from', null],
        ['incomplete on a half-typed date', { date: '05.10.20', time: '' }, 'from', undefined],
        ['incomplete on a day the month lacks', { date: '31.02.2026', time: '' }, 'from', undefined],
        ['incomplete on a half-typed time', { date: '05.10.2026', time: '10:' }, 'to', undefined],
        ['incomplete on an hour past 23', { date: '05.10.2026', time: '25:00' }, 'to', undefined],
    ])('%s', (_case, parts, boundary, expected) => {
        expect(combineAuditDateTime(parts, boundary)).toBe(expected);
    });
});

describe('splitAuditDateTime', () => {
    it.each<[AuditDateTimeParts, AuditDateBoundary, AuditDateTimeParts]>([
        [{ date: '05.10.2026', time: '14:30' }, 'from', { date: '05.10.2026', time: '14:30' }],
        [{ date: '05.10.2026', time: '14:30' }, 'to', { date: '05.10.2026', time: '14:30' }],
        [{ date: '05.10.2026', time: '' }, 'to', { date: '05.10.2026', time: '23:59' }],
    ])('shows %j combined as %s as %j', (parts, boundary, expected) => {
        expect(splitAuditDateTime(combineAuditDateTime(parts, boundary)!)).toEqual(expected);
    });

    it.each([null, 'not a date'])('is empty for %j', (value) => {
        expect(splitAuditDateTime(value)).toEqual({ date: '', time: '' });
    });
});
