import { StatusBadgeTone } from '@shared/components';

import { AccessStatus, accessStatusTone } from './status-badge-tone.util';

describe('accessStatusTone', () => {
    it.each<[AccessStatus, StatusBadgeTone]>([
        ['online', 'success'],
        ['active', 'success'],
        ['invited', 'warning'],
        ['offline', 'neutral'],
        ['deactivated', 'neutral'],
        ['expired', 'neutral'],
        ['revoked', 'neutral'],
    ])('%s → %s', (status, tone) => {
        expect(accessStatusTone(status)).toBe(tone);
    });

    it('gives a status the backend added later the neutral tone', () => {
        // The table rows are untyped, so a status the app does not know yet can reach it.
        expect(accessStatusTone('suspended' as AccessStatus)).toBe('neutral');
    });
});
