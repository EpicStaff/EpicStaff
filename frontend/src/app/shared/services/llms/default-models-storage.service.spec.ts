import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetDefaultModelsResponse } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { DefaultModelsStorageService } from './default-models-storage.service';

const DEFAULT_MODELS_URL = '/api/default-models/';

function defaultModels(agentDefault: number | null): GetDefaultModelsResponse {
    return {
        id: 1,
        agent_llm_config: agentDefault,
        flow_assistant_llm_config: null,
        cdt_llm_config: null,
        embedding_config: null,
        voice_llm_config: null,
        transcription_llm_config: null,
    };
}

describe('DefaultModelsStorageService loading the organization defaults', () => {
    let storage: DefaultModelsStorageService;
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        storage = TestBed.inject(DefaultModelsStorageService);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    it('sends one request for callers asking while the defaults load, and answers each of them', () => {
        const answered: (number | null | undefined)[] = [];

        storage.loadDefaultModels().subscribe((models) => answered.push(models?.agent_llm_config));
        storage.loadDefaultModels().subscribe((models) => answered.push(models?.agent_llm_config));
        http.expectOne(DEFAULT_MODELS_URL).flush(defaultModels(5));

        expect(answered).toEqual([5, 5]);
        expect(storage.defaultModels()?.agent_llm_config).toBe(5);
    });

    it('keeps the defaults of a forced reload when the request it overtook is answered after it', () => {
        storage.loadDefaultModels().subscribe();
        storage.loadDefaultModels(true).subscribe();
        const [older, newer] = http.match(DEFAULT_MODELS_URL);

        newer.flush(defaultModels(8));
        older.flush(defaultModels(5));

        expect(storage.defaultModels()?.agent_llm_config).toBe(8);
    });

    it('asks again after a failed request instead of keeping the failure', () => {
        storage.loadDefaultModels().subscribe({ error: () => undefined });
        http.expectOne(DEFAULT_MODELS_URL).flush('down', { status: 503, statusText: 'Service Unavailable' });

        storage.loadDefaultModels().subscribe();
        http.expectOne(DEFAULT_MODELS_URL).flush(defaultModels(5));

        expect(storage.defaultModels()?.agent_llm_config).toBe(5);
    });

    it('keeps defaults just saved when a request sent before the save is answered after it', () => {
        storage.loadDefaultModels().subscribe();
        const pending = http.expectOne(DEFAULT_MODELS_URL);

        storage.updateModelsInStorage(defaultModels(8));
        pending.flush(defaultModels(5));

        expect(storage.defaultModels()?.agent_llm_config).toBe(8);
    });
});
