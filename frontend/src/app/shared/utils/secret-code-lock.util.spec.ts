import { isSecretCodeLocked } from './secret-code-lock.util';

const USABLE_SECRET_IDS = new Set([7, 8]);
const canUseSecret = (secretId: number): boolean => USABLE_SECRET_IDS.has(secretId);

describe('isSecretCodeLocked', () => {
    it.each([
        ['leaves code reading only secrets the user may use open', [7, 8], false],
        ['locks code reading one secret the user may not use', [7, 9], true],
        ['locks code reading a secret the user cannot see', [7, null], true],
        ['leaves code reading no secret open', [], false],
    ])('%s', (_case, secretIds, expected) => {
        expect(isSecretCodeLocked(secretIds, canUseSecret)).toBe(expected);
    });
});
