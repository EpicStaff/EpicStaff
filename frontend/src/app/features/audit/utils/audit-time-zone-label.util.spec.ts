import { buildTimeZoneLabel } from './audit-time-zone-label.util';

describe('buildTimeZoneLabel', () => {
    it.each([
        ['Etc/GMT-2', 'UTC+02:00'],
        ['America/New_York', 'UTC-05:00'],
        ['Asia/Kolkata', 'UTC+05:30'],
        ['UTC', 'UTC+00:00'],
    ])('labels %s as %s', (zone, label) => {
        expect(buildTimeZoneLabel(zone, new Date('2026-01-15T12:00:00Z'))).toBe(label);
    });
});
