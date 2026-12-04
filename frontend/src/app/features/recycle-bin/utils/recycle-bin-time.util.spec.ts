import { purgeDate, timeLeftLabel } from './recycle-bin-time.util';

describe('recycle bin retention', () => {
    it('purges retention days after deletion and counts down to it', () => {
        const deletedAt = new Date('2026-10-06T18:00:00Z');

        expect(purgeDate(deletedAt, 7).toISOString()).toBe('2026-10-13T18:00:00.000Z');
        expect(timeLeftLabel(deletedAt, 7, new Date('2026-10-07T13:00:00Z'))).toBe('6 d 5 h');
        expect(timeLeftLabel(deletedAt, 7, new Date('2026-10-13T17:15:00Z'))).toBe('45 min');
        expect(timeLeftLabel(deletedAt, 7, new Date('2026-10-14T18:00:00Z'))).toBe('Any moment now');
    });
});
