import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ModelSchemas } from '@shared/models';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { ConfigService } from '../../../services/config';
import { ModelCatalogService } from './model-catalog.service';

const GPT_4O_SCHEMAS: ModelSchemas = {
    parameters: {
        type: 'object',
        properties: {
            temperature: { type: 'number', default: 0.7, minimum: 0, maximum: 2, 'x-widget': 'slider' },
        },
        additionalProperties: false,
    },
    connection: { type: 'object', properties: {}, additionalProperties: false },
    defaults: { temperature: 0.7 },
};

describe('ModelCatalogService', () => {
    let service: ModelCatalogService;
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as ConfigService },
            ],
        });
        service = TestBed.inject(ModelCatalogService);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    it('caches schemas per kind, provider and model, and asks again after a failure', () => {
        const url = '/api/ai-models/schemas/?kind=llm&provider=openai&model=gpt-4o';
        service.schemas('llm', 'openai', 'gpt-4o').subscribe({ error: () => undefined });
        http.expectOne(url).flush('Server error', { status: 500, statusText: 'Server Error' });

        const received: ModelSchemas[] = [];
        service.schemas('llm', 'openai', 'gpt-4o').subscribe((schemas) => received.push(schemas));
        http.expectOne(url).flush(GPT_4O_SCHEMAS);
        service.schemas('llm', 'openai', 'gpt-4o').subscribe((schemas) => received.push(schemas));
        http.expectNone(url);
        expect(received).toEqual([GPT_4O_SCHEMAS, GPT_4O_SCHEMAS]);

        service.schemas('embedding', 'openai', 'gpt-4o').subscribe();
        http.expectOne('/api/ai-models/schemas/?kind=embedding&provider=openai&model=gpt-4o').flush(GPT_4O_SCHEMAS);
    });

    it.each([
        ['another model', ['llm', 'openai', 'gpt-4o-mini']],
        ['another provider', ['llm', 'azure', 'gpt-4o']],
    ] as const)('fetches the schemas again for %s', (_case, [kind, provider, model]) => {
        service.schemas('llm', 'openai', 'gpt-4o').subscribe();
        http.expectOne('/api/ai-models/schemas/?kind=llm&provider=openai&model=gpt-4o').flush(GPT_4O_SCHEMAS);

        service.schemas(kind, provider, model).subscribe();

        http.expectOne(`/api/ai-models/schemas/?kind=${kind}&provider=${provider}&model=${model}`).flush(
            GPT_4O_SCHEMAS
        );
    });

    it('stars a model with a POST and unstars it with a DELETE', () => {
        const url = '/api/ai-models/favorite/?provider=openai&model=gpt-4o';
        service.setFavorite('openai', 'gpt-4o', true).subscribe();
        http.expectOne({ method: 'POST', url }).flush(null);

        service.setFavorite('openai', 'gpt-4o', false).subscribe();
        http.expectOne({ method: 'DELETE', url }).flush(null);
    });
});
