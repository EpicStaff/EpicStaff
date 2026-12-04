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
        [200, 100, true],
        [200, 101, false],
        [201, 100, true],
        [201, 101, false],
    ])('with chunk size %s accepts an overlap of %s: %s', (chunkSize, chunkOverlap, expected) => {
        const group = chunkingGroup(chunkSize, chunkOverlap);

        applyChunkOverlapLimit(group);

        expect(group.valid).toBe(expected);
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

    it('re-checks the untouched overlap whenever the chunk size changes', () => {
        const group = chunkingGroup(1000, 300);
        applyChunkOverlapLimit(group);

        group.get('chunk_size')?.setValue(500);
        expect(group.get('chunk_overlap')?.hasError('chunkOverlap')).toBe(true);

        group.get('chunk_size')?.setValue(600);
        expect(group.valid).toBe(true);
    });

    it('leaves a group without both chunking fields as it is', () => {
        const group = new FormGroup({ rows_in_chunk: new FormControl(5000) });

        expect(applyChunkOverlapLimit(group)).toBeNull();
        expect(group.valid).toBe(true);
    });
});
