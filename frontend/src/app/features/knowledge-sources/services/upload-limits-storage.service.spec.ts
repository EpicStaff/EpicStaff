import { TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import { StorageUploadLimits } from '../../files/models/storage.models';
import { StorageApiService } from '../../files/services/storage-api.service';
import { UploadLimitsStorageService } from './upload-limits-storage.service';

const LIMITS: StorageUploadLimits = {
    max_file_size: 1024 * 1024,
    max_knowledge_file_size: 2048,
    max_archive_size: 4096,
    free_bytes: 10 * 1024,
    archive_suffixes: ['.zip'],
    document_extensions: ['.docx'],
};

/**
 * Each test wires a fresh TestBed so the root-provided service and its one-shot subscription
 * are recreated. `response` controls when and with what value the HTTP call resolves.
 */
function setup(): {
    service: UploadLimitsStorageService;
    response: Subject<StorageUploadLimits>;
    callCount: () => number;
} {
    const response = new Subject<StorageUploadLimits>();
    const getUploadLimits = vi.fn(() => response.asObservable());
    TestBed.configureTestingModule({
        providers: [{ provide: StorageApiService, useValue: { getUploadLimits } }],
    });
    return {
        service: TestBed.inject(UploadLimitsStorageService),
        response,
        callCount: () => getUploadLimits.mock.calls.length,
    };
}

describe('UploadLimitsStorageService', () => {
    it('does not fetch until a signal is read', () => {
        const { callCount } = setup();

        expect(callCount()).toBe(0);
    });

    it('fetches once and shares the result across every signal read', () => {
        const { service, response, callCount } = setup();

        service.uploadLimits();
        service.maxKnowledgeFileBytes();
        service.knowledgeUploadLimitHint();
        service.hasLoaded();
        response.next(LIMITS);
        response.complete();

        expect(callCount()).toBe(1);
    });

    it('exposes the response and the derived fields after success', () => {
        const { service, response } = setup();

        expect(service.hasLoaded()).toBe(false);
        response.next(LIMITS);
        response.complete();

        expect(service.hasLoaded()).toBe(true);
        expect(service.uploadLimits()).toEqual(LIMITS);
        expect(service.maxKnowledgeFileBytes()).toBe(2048);
        expect(service.knowledgeUploadLimitHint()).toContain('Max file size');
    });

    it('marks loaded and keeps uploadLimits null when the request fails', () => {
        const { service, response } = setup();

        service.hasLoaded();
        response.error(new Error('boom'));

        expect(service.hasLoaded()).toBe(true);
        expect(service.uploadLimits()).toBeNull();
        expect(service.maxKnowledgeFileBytes()).toBeNull();
        expect(service.knowledgeUploadLimitHint()).toBeNull();
    });

    it('fetches again after clear()', () => {
        const { service, response, callCount } = setup();

        service.uploadLimits();
        response.next(LIMITS);
        response.complete();
        expect(callCount()).toBe(1);

        service.clear();
        expect(service.hasLoaded()).toBe(false);
        expect(service.uploadLimits()).toBeNull();
        expect(callCount()).toBe(2);
    });
});
