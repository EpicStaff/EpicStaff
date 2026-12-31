import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { AppStorageService } from '../app-storage.service';
import { provideSharedStorages } from '../shared-storages.providers';
import { BinnedModelConfigKind, BinnedModelConfigsService } from './binned-model-configs.service';

const LLM_BIN = '/api/llm-configs/recycle-bin/';

function setup(): { service: BinnedModelConfigsService; http: HttpTestingController } {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            provideSharedStorages(),
        ],
    });
    return { service: TestBed.inject(BinnedModelConfigsService), http: TestBed.inject(HttpTestingController) };
}

function page(...results: { id: number; name: string }[]): object {
    return { count: results.length, next: null, previous: null, results };
}

describe('BinnedModelConfigsService', () => {
    // Ids overlap across the kinds, so a name is asked for by kind and id.
    it.each<[BinnedModelConfigKind, BinnedModelConfigKind, string]>([
        ['llm', 'embedding', 'llm-configs'],
        ['embedding', 'llm', 'embedding-configs'],
        ['decision', 'llm', 'decision-configs'],
        ['openai', 'gemini', 'openai-realtime-configs'],
        ['elevenlabs', 'openai', 'elevenlabs-realtime-configs'],
        ['gemini', 'openai', 'gemini-realtime-configs'],
    ])('names a binned %s config, and not a %s one with the same id', (kind, otherKind, path) => {
        const { service, http } = setup();

        service.load(kind).subscribe();
        http.expectOne((request) => request.url === `/api/${path}/recycle-bin/`).flush(page({ id: 7, name: 'Old' }));

        expect(service.nameOf(kind, 7)).toBe('Old');
        expect(service.nameOf(kind, 8)).toBeNull();
        expect(service.nameOf(otherKind, 7)).toBeNull();
    });

    it('asks the server once for a kind, however many pickers load it', () => {
        const { service, http } = setup();

        service.load('llm').subscribe();
        service.load('llm').subscribe();
        http.expectOne((request) => request.url === LLM_BIN).flush(page({ id: 7, name: 'Old' }));
        service.load('llm').subscribe();

        http.verify();
    });

    it('stays empty and completes without an error when the user may not read the bin', () => {
        const { service, http } = setup();
        const observer = { error: vi.fn(), complete: vi.fn() };

        service.load('llm').subscribe(observer);
        http.expectOne((request) => request.url === LLM_BIN).flush(null, { status: 403, statusText: 'Forbidden' });

        expect(observer.error).not.toHaveBeenCalled();
        expect(observer.complete).toHaveBeenCalledTimes(1);
        expect(service.nameOf('llm', 7)).toBeNull();
    });

    it('replaces the names on a forced load, keeping a config deleted while it was in flight', () => {
        const { service, http } = setup();
        service.load('llm').subscribe();
        http.expectOne((request) => request.url === LLM_BIN).flush(page({ id: 7, name: 'Restored elsewhere' }));

        service.load('llm', true).subscribe();
        const forced = http.expectOne((request) => request.url === LLM_BIN);
        service.add('llm', [{ id: 1, name: 'Just deleted' }]);
        forced.flush(page({ id: 8, name: 'Deleted elsewhere' }));

        expect(service.nameOf('llm', 7)).toBeNull();
        expect(service.nameOf('llm', 8)).toBe('Deleted elsewhere');
        expect(service.nameOf('llm', 1)).toBe('Just deleted');
    });

    it('ignores an answer that a newer request has overtaken', () => {
        const { service, http } = setup();
        service.load('llm').subscribe();
        const older = http.expectOne((request) => request.url === LLM_BIN);
        service.load('llm', true).subscribe();
        http.expectOne((request) => request.url === LLM_BIN && request !== older.request).flush(
            page({ id: 8, name: 'Deleted elsewhere' })
        );

        if (!older.cancelled) older.flush(page({ id: 7, name: 'Restored elsewhere' }));

        expect(service.nameOf('llm', 7)).toBeNull();
        expect(service.nameOf('llm', 8)).toBe('Deleted elsewhere');
    });

    it("drops the names when the organization changes, and loads the new one's", () => {
        const { service, http } = setup();
        service.load('llm').subscribe();
        http.expectOne((request) => request.url === LLM_BIN).flush(page({ id: 7, name: 'Acme model' }));

        // What an organization switch does to every shared storage.
        TestBed.inject(AppStorageService).clearAll();
        expect(service.nameOf('llm', 7)).toBeNull();

        service.load('llm').subscribe();
        http.expectOne((request) => request.url === LLM_BIN).flush(page({ id: 9, name: 'Beta model' }));
        expect(service.nameOf('llm', 9)).toBe('Beta model');
    });

    it('ignores an answer for the previous organization that lands after the change', () => {
        const { service, http } = setup();
        service.load('llm').subscribe();
        const acmeRequest = http.expectOne((request) => request.url === LLM_BIN);

        TestBed.inject(AppStorageService).clearAll();
        service.load('llm').subscribe();
        const betaRequest = http.match((request) => request.url === LLM_BIN);
        betaRequest.forEach((request) => request.flush(page({ id: 9, name: 'Beta model' })));
        if (!acmeRequest.cancelled) acmeRequest.flush(page({ id: 7, name: 'Acme model' }));

        expect(service.nameOf('llm', 7)).toBeNull();
        expect(service.nameOf('llm', 9)).toBe('Beta model');
    });
});
