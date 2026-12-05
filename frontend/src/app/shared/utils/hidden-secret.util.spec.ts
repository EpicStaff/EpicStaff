import { FormControl, FormGroup, Validators } from '@angular/forms';

import { hiddenSecretOf, lockHiddenSecret, relaxRequiredForHiddenSecret } from './hidden-secret.util';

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

describe('lockHiddenSecret', () => {
    it.each([
        [
            'locks a field holding a hidden secret, which then still reads as null and blocks no save',
            null,
            { name: 'Payroll key', kind: 'secret' },
            true,
        ],
        ['leaves a field holding a visible secret changeable', 7, null, false],
        ['leaves an empty field changeable', null, null, false],
    ])('%s', (_case, secretId, hidden, locked) => {
        const form = new FormGroup({
            custom_name: new FormControl('Payroll'),
            api_key_secret_id: new FormControl<number | null>(secretId, Validators.required),
        });

        lockHiddenSecret(form.controls.api_key_secret_id, hidden);

        expect(form.controls.api_key_secret_id.disabled).toBe(locked);
        expect(form.getRawValue().api_key_secret_id).toBe(secretId);
        if (locked) expect(form.valid).toBe(true);
    });
});
