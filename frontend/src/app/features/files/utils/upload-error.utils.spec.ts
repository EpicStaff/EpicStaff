import { HttpErrorResponse } from '@angular/common/http';

import {
    describeUploadError,
    FileTooLargeError,
    isStorageQuotaExceeded,
    UploadSkippedError,
} from './upload-error.utils';

function httpError(status: number, body: unknown): HttpErrorResponse {
    return new HttpErrorResponse({ status, error: body, url: '/api/storage/upload/stream?filename=a.txt' });
}

function envelope(status: number, code: string): HttpErrorResponse {
    return httpError(status, {
        type: 'client_error',
        errors: [{ code, detail: 'server text', attr: null, context: null }],
    });
}

describe('upload error handling', () => {
    it('retries only failures that a re-send can fix and recognises the quota stop', () => {
        const canRetry = (error: unknown): boolean => describeUploadError(error).canRetry;

        expect(canRetry(envelope(413, 'storage_quota_exceeded'))).toBe(false);
        expect(canRetry(envelope(413, 'upload_too_large'))).toBe(false);
        expect(canRetry(new FileTooLargeError(2 * 1024 ** 3))).toBe(false);
        expect(canRetry(envelope(429, 'org_upload_limit_reached'))).toBe(true);
        expect(canRetry(envelope(503, 'storage_unavailable'))).toBe(true);
        expect(canRetry(envelope(408, 'upload_idle_timeout'))).toBe(true);
        expect(canRetry(new UploadSkippedError(null))).toBe(true);

        expect(isStorageQuotaExceeded(envelope(413, 'storage_quota_exceeded'))).toBe(true);
        expect(isStorageQuotaExceeded(envelope(413, 'upload_too_large'))).toBe(false);
        expect(isStorageQuotaExceeded(new Error('x'))).toBe(false);
    });

    it('falls back on the status when the body has no known code', () => {
        const canRetry = (error: unknown): boolean => describeUploadError(error).canRetry;

        expect(canRetry(httpError(400, { message: "Archive 'a.zip' contains executable files: run.exe" }))).toBe(false);
        expect(canRetry(httpError(413, '<html>Request Entity Too Large</html>'))).toBe(false);
        expect(canRetry(httpError(403, { detail: 'nope' }))).toBe(false);
        expect(canRetry(httpError(504, null))).toBe(true);
    });
});
