import { ImportFromStorageResponse } from '../models/document.model';
import { buildStorageImportSummary } from './storage-import.util';

describe('buildStorageImportSummary', () => {
    // Files a folder brings that the user may not export are skipped; the rest of the folder is imported.
    it('counts the files of a folder the user may not export among the skipped ones', () => {
        const response: ImportFromStorageResponse = {
            message: 'ok',
            documents: [],
            skipped: [
                { storage_file_id: 1, path: 'docs/a.png', reason: 'unsupported_type' },
                { storage_file_id: 2, path: 'docs/salaries.pdf', reason: 'export_not_allowed' },
                { storage_file_id: 3, path: 'docs/bonuses.pdf', reason: 'export_not_allowed' },
            ],
        };

        expect(buildStorageImportSummary(response)).toEqual({
            kind: 'warning',
            message: "0 documents imported, 3 skipped (1 unsupported type, 2 you can't export)",
        });
    });
});
