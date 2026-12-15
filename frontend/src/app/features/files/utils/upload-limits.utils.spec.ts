import { StorageUploadLimits } from '../models/storage.models';
import { uploadLimitFor, usableUploadLimits } from './upload-limits.utils';

const MB = 1024 * 1024;

const LIMITS: StorageUploadLimits = {
    max_file_size: 500 * MB,
    max_knowledge_file_size: 100 * MB,
    max_archive_size: 50 * MB,
    free_bytes: 0,
    archive_suffixes: ['.tar', '.tar.gz', '.tgz', '.zip'],
    document_extensions: ['.docx', '.pack.zip'],
};

describe('uploadLimitFor', () => {
    it('applies the archive cap to archives only, with document extensions winning', () => {
        expect(uploadLimitFor('bundle.ZIP', LIMITS)).toBe(50 * MB);
        expect(uploadLimitFor('x.tar.gz', LIMITS)).toBe(50 * MB);
        expect(uploadLimitFor('dump.sql.gz', LIMITS)).toBe(500 * MB);
        expect(uploadLimitFor('report.docx', LIMITS)).toBe(500 * MB);
        expect(uploadLimitFor('model.pack.zip', LIMITS)).toBe(500 * MB);
        expect(uploadLimitFor('notes.txt', { ...LIMITS, max_file_size: null })).toBeNull();
    });
});

describe('usableUploadLimits', () => {
    // Without the archive lists no size cap is checked, so files the backend accepts are not rejected.
    it.each(['archive_suffixes', 'document_extensions'] as const)(
        'is null for an older backend response without %s',
        (key) => {
            const legacy: Partial<StorageUploadLimits> = { ...LIMITS };
            delete legacy[key];
            expect(usableUploadLimits(legacy as StorageUploadLimits)).toBeNull();
        }
    );

    it('keeps a complete response', () => {
        expect(usableUploadLimits(LIMITS)).toBe(LIMITS);
    });
});
