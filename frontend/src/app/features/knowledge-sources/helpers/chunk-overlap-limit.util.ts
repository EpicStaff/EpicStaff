import { AbstractControl, ValidationErrors } from '@angular/forms';
import { maxChunkOverlap } from '@shared/utils';
import { Subscription } from 'rxjs';

const CHUNK_SIZE_FIELD = 'chunk_size';
const CHUNK_OVERLAP_FIELD = 'chunk_overlap';

/**
 * Makes the group's `chunk_overlap` invalid while it is more than half of its `chunk_size`, the limit the backend
 * rejects a save with. The overlap is re-checked whenever the size changes, so lowering the size flags it at once.
 * A group without both fields is left as it is.
 * @returns the size subscription to drop when the group is replaced, or `null` when nothing was wired.
 */
export function applyChunkOverlapLimit(group: AbstractControl): Subscription | null {
    const chunkSize = group.get(CHUNK_SIZE_FIELD);
    const chunkOverlap = group.get(CHUNK_OVERLAP_FIELD);
    if (!chunkSize || !chunkOverlap) return null;

    chunkOverlap.addValidators((control) => validateOverlap(control.value, chunkSize.value));
    chunkOverlap.updateValueAndValidity();

    return chunkSize.valueChanges.subscribe(() => {
        chunkOverlap.updateValueAndValidity();
        // The user changed the size, not the overlap: show the reason on the overlap without waiting for it to be touched.
        if (chunkOverlap.hasError('chunkOverlap')) chunkOverlap.markAsTouched();
    });
}

function validateOverlap(overlap: unknown, size: unknown): ValidationErrors | null {
    // A missing or non-numeric value is reported by the field's own validators.
    if (typeof overlap !== 'number' || typeof size !== 'number') return null;

    const maxOverlap = maxChunkOverlap(size);
    return overlap <= maxOverlap ? null : { chunkOverlap: `Must be at most half of the chunk size (${maxOverlap}).` };
}
