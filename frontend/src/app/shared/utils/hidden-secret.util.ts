import { AbstractControl, Validators } from '@angular/forms';

import type { HiddenSelectValue } from '../components/select/select.component';

/**
 * The secret a single secret field holds that the reader can't see: its id reads as null and its name comes from
 * the record's `reference_names`. Null when the field holds a visible secret or none.
 */
export function hiddenSecretOf(
    secretId: number | null | undefined,
    referenceName: string | null | undefined
): HiddenSelectValue | null {
    return secretId === null && referenceName ? { name: referenceName, kind: 'secret' } : null;
}

/** A hidden saved secret fills a required secret field: sending null back keeps it. */
export function relaxRequiredForHiddenSecret(control: AbstractControl, hidden: HiddenSelectValue | null): void {
    if (!hidden) return;
    control.removeValidators(Validators.required);
    control.updateValueAndValidity();
}
