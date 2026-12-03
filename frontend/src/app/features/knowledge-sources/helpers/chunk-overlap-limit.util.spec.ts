import { FormControl, FormGroup, Validators } from '@angular/forms';

import { applyChunkOverlapLimit } from './chunk-overlap-limit.util';

function chunkingGroup(chunkSize: number | null, chunkOverlap: number | null): FormGroup {
    return new FormGroup({
        chunk_size: new FormControl<number | null>(chunkSize),
        chunk_overlap: new FormControl<number | null>(chunkOverlap, [Validators.min(0)]),
    });
}

describe('applyChunkOverlapLimit', () => {
    it.each<[number, number, boolean]>([
        [200, 0, true],
        [200, 100, true],
        [200, 101, false],
        [201, 100, true],
        [201, 101, false],
        [20, 10, true],
        [20, 11, false],
    ])('with chunk size %s accepts an overlap of %s: %s', (chunkSize, chunkOverlap, expected) => {
        const group = chunkingGroup(chunkSize, chunkOverlap);

        applyChunkOverlapLimit(group);

        expect(group.valid).toBe(expected);
    });

    it('words the error with the largest overlap allowed', () => {
        const group = chunkingGroup(201, 150);

        applyChunkOverlapLimit(group);

        expect(group.get('chunk_overlap')?.errors).toEqual({
            chunkOverlap: 'Must be at most half of the chunk size (100).',
        });
    });

    it('keeps the field validators the overlap already had', () => {
        const group = chunkingGroup(200, -1);

        applyChunkOverlapLimit(group);

        expect(group.get('chunk_overlap')?.hasError('min')).toBe(true);
    });

    it.each<[number | null, number | null]>([
        [null, 500],
        [200, null],
    ])('leaves a missing value (size %s, overlap %s) to the field validators', (chunkSize, chunkOverlap) => {
        const group = chunkingGroup(chunkSize, chunkOverlap);

        applyChunkOverlapLimit(group);

        expect(group.get('chunk_overlap')?.hasError('chunkOverlap')).toBe(false);
    });

    it('flags the untouched overlap as soon as the size drops below twice the overlap', () => {
        const group = chunkingGroup(1000, 300);
        applyChunkOverlapLimit(group);

        group.get('chunk_size')?.setValue(500);

        const chunkOverlap = group.get('chunk_overlap');
        expect(chunkOverlap?.hasError('chunkOverlap')).toBe(true);
        expect(chunkOverlap?.touched).toBe(true);
    });

    it('clears the error once the size grows back to twice the overlap', () => {
        const group = chunkingGroup(500, 300);
        applyChunkOverlapLimit(group);

        group.get('chunk_size')?.setValue(600);

        expect(group.valid).toBe(true);
    });

    it('leaves a group without both chunking fields as it is', () => {
        const group = new FormGroup({ rows_in_chunk: new FormControl(5000) });

        expect(applyChunkOverlapLimit(group)).toBeNull();
        expect(group.valid).toBe(true);
    });
});
