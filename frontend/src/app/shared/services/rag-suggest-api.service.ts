import { HttpClient, HttpHeaders } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { GraphSuggestRequest, NaiveSuggestRequest, SuggestResponse } from '@shared/models';
import { finalize, Observable, shareReplay } from 'rxjs';

import { ConfigService } from '../../services/config';
import { RagSuggestApi } from './rag-suggest.token';

@Injectable({
    providedIn: 'root',
})
export class RagSuggestApiService implements RagSuggestApi {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    private readonly headers = new HttpHeaders({
        'Content-Type': 'application/json',
    });

    // In-flight suggest-search-params requests, keyed by their exact params.
    // Whatever triggers a duplicate call (two component instances, a re-fired
    // effect, a double-click reopening the dialog, etc.), this guarantees only
    // one actual HTTP request is ever in flight for the same params — every
    // caller during that window shares the same response instead of the
    // backend seeing two identical requests.
    private readonly inFlightNaiveSuggest = new Map<string, Observable<SuggestResponse>>();
    private readonly inFlightGraphSuggest = new Map<string, Observable<SuggestResponse>>();

    // POST suggest search params for naive RAG
    suggestNaiveSearchParams(body: NaiveSuggestRequest): Observable<SuggestResponse> {
        const key = `${body.knowledge_collection_id}|${JSON.stringify(body.user_custom_params ?? null)}`;
        const existing = this.inFlightNaiveSuggest.get(key);
        if (existing) return existing;

        const url = `${this.configService.apiUrl}naive-rag/suggest-search-params/`;
        const request$ = this.http.post<SuggestResponse>(url, body, { headers: this.headers }).pipe(
            finalize(() => this.inFlightNaiveSuggest.delete(key)),
            shareReplay(1)
        );
        this.inFlightNaiveSuggest.set(key, request$);
        return request$;
    }

    // POST suggest search params for graph RAG
    suggestGraphSearchParams(body: GraphSuggestRequest): Observable<SuggestResponse> {
        const key = `${body.knowledge_collection_id}|${body.llm_config_id}|${body.search_method}|${JSON.stringify(body.user_custom_params ?? null)}`;
        const existing = this.inFlightGraphSuggest.get(key);
        if (existing) return existing;

        const url = `${this.configService.apiUrl}graph-rag/suggest-search-params/`;
        const request$ = this.http.post<SuggestResponse>(url, body, { headers: this.headers }).pipe(
            finalize(() => this.inFlightGraphSuggest.delete(key)),
            shareReplay(1)
        );
        this.inFlightGraphSuggest.set(key, request$);
        return request$;
    }
}
