import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetLlmConfigRequest, SystemOneConfig } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { FullSystemOneConfig, FullSystemOneConfigService } from './full-system-one-config.service';

const LLM_CONFIGS = [
    { id: 30, custom_name: 'Main chat', provider: 'openai', model_name: 'gpt-4o' },
] as GetLlmConfigRequest[];

function systemOneConfig(overrides: Partial<SystemOneConfig>): SystemOneConfig {
    return {
        id: 1,
        custom_name: 'classifier',
        provider: 'typesafe',
        model_name: 'typesafe/jev-1.14.0',
        llm_config: null,
        ...overrides,
    } as SystemOneConfig;
}

describe('FullSystemOneConfigService', () => {
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    /** Loads through the service, answering the System One configs and the LLM configs requests. */
    function load(config: SystemOneConfig): FullSystemOneConfig[] {
        let loaded: FullSystemOneConfig[] = [];
        TestBed.inject(FullSystemOneConfigService)
            .getFullSystemOneConfigs()
            .subscribe((configs) => (loaded = configs));
        http.expectOne((request) => request.url === '/api/system-one-configs/').flush({ results: [config] });
        http.expectOne((request) => request.url === '/api/llm-configs/').flush({ results: LLM_CONFIGS });
        return loaded;
    }

    it.each([
        { case: 'a catalog provider: its own model', config: {}, model: 'typesafe/jev-1.14.0', provider: 'typesafe' },
        {
            case: 'the llm provider: the model of the LLM config it links',
            config: { provider: 'llm', model_name: null, llm_config: 30 },
            model: 'gpt-4o',
            provider: 'llm',
        },
        {
            case: 'the llm provider linking an LLM config that is not there',
            config: { provider: 'llm', model_name: null, llm_config: 99 },
            model: 'No model',
            provider: 'llm',
        },
        {
            case: 'a catalog provider without a model',
            config: { model_name: null },
            model: 'No model',
            provider: 'typesafe',
        },
        {
            case: 'an empty provider: no provider, so the selector lists it under "Other"',
            config: { provider: '' },
            model: 'typesafe/jev-1.14.0',
            provider: null,
        },
    ])('names the model and provider of $case', ({ config, model, provider }) => {
        const [loaded] = load(systemOneConfig(config));

        expect(loaded.modelDetails).toEqual({ name: model });
        expect(loaded.providerDetails).toEqual(provider === null ? null : { name: provider });
    });
});
