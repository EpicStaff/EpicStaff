import { TestBed } from '@angular/core/testing';

import { FileListService } from './files-list.service';

const MAX_FILE_BYTES = 1024;

function fileOf(name: string, size: number): File {
    return new File(['x'.repeat(size)], name);
}

describe('FileListService empty files', () => {
    let service: FileListService;
    const empty = fileOf('empty.txt', 0);
    const notes = fileOf('notes.txt', 8);

    beforeEach(() => {
        service = TestBed.inject(FileListService);
    });

    it('leaves an empty file out of the files to upload, keeping the non-empty one', () => {
        expect(service.filterValidFiles([empty, notes], MAX_FILE_BYTES).map((file) => file.name)).toEqual([
            'notes.txt',
        ]);
        expect(service.filterValidFiles([empty, notes], null).map((file) => file.name)).toEqual(['notes.txt']);
    });

    it('marks an empty file as empty in the displayed list, and a non-empty one as not', () => {
        const displayed = service.transformFilesToDisplayedDocuments([empty, notes], 4, MAX_FILE_BYTES);

        expect(displayed).toEqual([
            expect.objectContaining({ file_name: 'empty.txt', isNonEmpty: false }),
            expect.objectContaining({ file_name: 'notes.txt', isNonEmpty: true }),
        ]);
    });
});
