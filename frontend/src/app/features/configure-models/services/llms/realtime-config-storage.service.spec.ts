import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ProviderToken } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { AppStorageService } from '@shared/services';
import { firstValueFrom, lastValueFrom, Observable } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { provideConfigureModelsStorages } from '../../configure-models.providers';
import { ElevenLabsRealtimeConfigStorageService } from './elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from './gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from './openai-realtime-config-storage.service';

/** What the AI Models page reads from each voice provider's storage. */
interface VoiceConfigStorage {
    getAllConfigs(): Observable<{ id: number }[]>;
    configs(): { id: number }[];
    isConfigsLoaded(): boolean;
}

const STORAGES: { provider: string; storage: ProviderToken<VoiceConfigStorage>; url: string }[] = [
    { provider: 'OpenAI', storage: OpenAIRealtimeConfigStorageService, url: '/api/openai-realtime-configs/' },
    { provider: 'Gemini', storage: GeminiRealtimeConfigStorageService, url: '/api/gemini-realtime-configs/' },
    {
        provider: 'ElevenLabs',
        storage: ElevenLabsRealtimeConfigStorageService,
        url: '/api/elevenlabs-realtime-configs/',
    },
];

describe('Voice model config storages', () => {
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                provideConfigureModelsStorages(),
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    it.each(STORAGES)(
        '$provider: after an organization switch the configs are fetched again, not served from the old organization',
        async ({ storage: storageClass, url }) => {
            const storage = TestBed.inject(storageClass);
            const firstOrg = firstValueFrom(storage.getAllConfigs());
            http.expectOne({ method: 'GET', url }).flush({ results: [{ id: 1 }, { id: 2 }] });
            expect((await firstOrg).map(({ id }) => id)).toEqual([1, 2]);

            // What an organization switch and a sign-out do.
            TestBed.inject(AppStorageService).clearAll();

            const secondOrg = firstValueFrom(storage.getAllConfigs());
            http.expectOne({ method: 'GET', url }).flush({ results: [{ id: 9 }] });
            expect((await secondOrg).map(({ id }) => id)).toEqual([9]);
        }
    );

    it.each(STORAGES)(
        '$provider: a list request still in flight at an organization switch answers its caller but never fills the configs',
        async ({ storage: storageClass, url }) => {
            const storage = TestBed.inject(storageClass);
            // Waits for completion, as a forkJoin over the providers does.
            const oldOrgCaller = lastValueFrom(storage.getAllConfigs());
            const oldOrgRequest = http.expectOne({ method: 'GET', url });

            // What an organization switch and a sign-out do.
            TestBed.inject(AppStorageService).clearAll();

            expect(storage.configs()).toEqual([]);
            expect(storage.isConfigsLoaded()).toBe(false);

            const newOrgCaller = lastValueFrom(storage.getAllConfigs());
            const newOrgRequest = http.expectOne({ method: 'GET', url });
            const secondNewOrgCaller = lastValueFrom(storage.getAllConfigs());
            http.expectNone({ method: 'GET', url });

            oldOrgRequest.flush({ results: [{ id: 1 }, { id: 2 }] });

            expect((await oldOrgCaller).map(({ id }) => id)).toEqual([1, 2]);
            expect(storage.configs()).toEqual([]);
            expect(storage.isConfigsLoaded()).toBe(false);
            // The late answer does not end the sharing of the new organization's request.
            const thirdNewOrgCaller = lastValueFrom(storage.getAllConfigs());
            http.expectNone({ method: 'GET', url });

            newOrgRequest.flush({ results: [{ id: 9 }] });

            expect((await newOrgCaller).map(({ id }) => id)).toEqual([9]);
            expect((await secondNewOrgCaller).map(({ id }) => id)).toEqual([9]);
            expect((await thirdNewOrgCaller).map(({ id }) => id)).toEqual([9]);
            expect(storage.configs().map(({ id }) => id)).toEqual([9]);
            expect(storage.isConfigsLoaded()).toBe(true);
        }
    );
});
