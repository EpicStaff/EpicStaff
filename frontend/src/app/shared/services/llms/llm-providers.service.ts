import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable } from '@angular/core';
import { ActionCode, LLMProvider, ModelTypes, ProviderModelType, ResourceCode } from '@shared/models';
import { Observable } from 'rxjs';
import { map } from 'rxjs/operators';

import { withPermission } from '../../../core/http/permission-context';
import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';

/** The `model_type` query value the providers endpoint filters by. */
const PROVIDER_MODEL_TYPE_PARAMS: Record<ProviderModelType, string> = {
    [ModelTypes.LLM]: 'llm',
    [ModelTypes.EMBEDDING]: 'embedding',
};

@Injectable({
    providedIn: 'root',
})
export class LLMProvidersService {
    constructor(
        private http: HttpClient,
        private configService: ConfigService
    ) {}

    private get apiUrl(): string {
        return this.configService.apiUrl + 'providers/';
    }

    getProviders(): Observable<LLMProvider[]> {
        const params = new HttpParams().set('limit', '1000');

        return this.http
            .get<ApiGetRequest<LLMProvider>>(this.apiUrl, {
                params,
                context: withPermission<ApiGetRequest<LLMProvider>>(ResourceCode.LlmConfigs, ActionCode.Read, {
                    count: 0,
                    next: null,
                    previous: null,
                    results: [],
                }),
            })
            .pipe(map((response: ApiGetRequest<LLMProvider>) => response.results));
    }

    getProvidersByQuery(type: ProviderModelType): Observable<LLMProvider[]> {
        const params = new HttpParams().set('limit', '1000').set('model_type', PROVIDER_MODEL_TYPE_PARAMS[type]);

        return this.http
            .get<ApiGetRequest<LLMProvider>>(this.apiUrl, {
                params,
                context: withPermission<ApiGetRequest<LLMProvider>>(ResourceCode.LlmConfigs, ActionCode.Read, {
                    count: 0,
                    next: null,
                    previous: null,
                    results: [],
                }),
            })
            .pipe(map((response: ApiGetRequest<LLMProvider>) => response.results));
    }
}
