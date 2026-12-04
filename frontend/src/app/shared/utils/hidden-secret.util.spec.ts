import { FormControl, Validators } from '@angular/forms';

import { hiddenSecretOf, relaxRequiredForHiddenSecret } from './hidden-secret.util';

describe('hiddenSecretOf', () => {
    it.each([
        ['a hidden secret, named', null, 'Payroll key', { name: 'Payroll key', kind: 'secret' }],
        ['a visible secret', 7, 'Payroll key', null],
        ['no secret at all', null, null, null],
        ['a record read without names', undefined, undefined, null],
    ])('%s', (_case, secretId, referenceName, expected) => {
        expect(hiddenSecretOf(secretId, referenceName)).toEqual(expected);
    });
});

describe('relaxRequiredForHiddenSecret', () => {
    it.each([
        ['fills the required field with a hidden secret', { name: 'Payroll key', kind: 'secret' }, true],
        ['leaves an empty field required without one', null, false],
    ])('%s', (_case, hidden, valid) => {
        const control = new FormControl<number | null>(null, Validators.required);

        relaxRequiredForHiddenSecret(control, hidden);

        expect(control.valid).toBe(valid);
    });
});
