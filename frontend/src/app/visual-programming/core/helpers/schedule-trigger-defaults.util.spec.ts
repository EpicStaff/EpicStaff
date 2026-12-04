import { defaultScheduleStartDateTime } from './schedule-trigger-defaults.util';

describe('defaultScheduleStartDateTime', () => {
    // Local wall-clock dates: the default start follows the browser clock.
    it.each([
        ['just after the hour', new Date(2026, 9, 23, 13, 1, 45), '2026-10-23T13:30:00'],
        ['just before the half hour', new Date(2026, 9, 23, 13, 29, 59), '2026-10-23T13:30:00'],
        ['exactly on the hour', new Date(2026, 9, 23, 13, 0, 0), '2026-10-23T13:30:00'],
        ['exactly on the half hour', new Date(2026, 9, 23, 13, 30, 0), '2026-10-23T14:00:00'],
        ['past the half hour', new Date(2026, 9, 23, 13, 31, 0), '2026-10-23T14:00:00'],
        ['late on the last day of the year', new Date(2026, 11, 31, 23, 50, 12), '2027-01-01T00:00:00'],
        ['late on the last day of a month', new Date(2026, 1, 28, 23, 45, 0), '2026-03-01T00:00:00'],
    ])('rounds a clock %s up to the next :00 or :30', (_case, now, expected) => {
        expect(defaultScheduleStartDateTime(now)).toBe(expected);
    });
});
