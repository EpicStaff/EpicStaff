import { HttpClient, HttpHeaders } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';
import { fetchAllPages, fetchAllPagesWithin } from '@shared/utils';
import { Observable } from 'rxjs';

import { withPermission } from '../../../core/http/permission-context';
import { ApiGetRequest } from '../../../core/models/api-request.model';
import { InspectResult } from '../../../core/models/review-item.model';
import { ConfigService } from '../../../services/config';
import { KNOWLEDGE_LIST_MAX_LIMIT } from '../constants/constants';
import {
    CreateCollectionDtoRequest,
    CreateCollectionDtoResponse,
    DeleteCollectionResponse,
    GetCollectionDocumentsResponse,
    GetCollectionRagsResponse,
    GetCollectionRequest,
} from '../models/collection.model';

@Injectable({
    providedIn: 'root',
})
export class CollectionsApiService {
    private http = inject(HttpClient);
    private configService = inject(ConfigService);

    private readonly httpHeaders = new HttpHeaders({
        'Content-Type': 'application/json',
    });

    private get apiUrl(): string {
        return `${this.configService.apiUrl}source-collections/`;
    }

    createCollection(): Observable<CreateCollectionDtoResponse> {
        const data: CreateCollectionDtoRequest = { collection_name: '' };

        return this.http.post<CreateCollectionDtoResponse>(this.apiUrl, data, {
            headers: this.httpHeaders,
        });
    }

    getCollections(): Observable<GetCollectionRequest[]> {
        const context = withPermission<ApiGetRequest<GetCollectionRequest>>(
            ResourceCode.KnowledgeSources,
            ActionCode.Read,
            { count: 0, next: null, previous: null, results: [] }
        );

        return fetchAllPages(
            (limit, offset) =>
                this.http.get<ApiGetRequest<GetCollectionRequest>>(this.apiUrl, { context, params: { limit, offset } }),
            KNOWLEDGE_LIST_MAX_LIMIT
        );
    }

    getCollectionById(id: number): Observable<CreateCollectionDtoResponse> {
        return this.http.get<CreateCollectionDtoResponse>(`${this.apiUrl}${id}/`);
    }

    getRagsByCollectionId(id: number): Observable<GetCollectionRagsResponse[]> {
        return this.http.get<GetCollectionRagsResponse[]>(`${this.apiUrl}${id}/available-rags/`, {
            context: withPermission<GetCollectionRagsResponse[]>(ResourceCode.KnowledgeSources, ActionCode.Read, []),
        });
    }

    getDocumentsByCollectionId(id: number): Observable<GetCollectionDocumentsResponse> {
        return fetchAllPagesWithin(
            (limit, offset) =>
                this.http.get<GetCollectionDocumentsResponse>(`${this.apiUrl}${id}/documents/`, {
                    params: { limit, offset },
                }),
            ({ document_count, documents }) => ({ count: document_count, results: documents }),
            (response, documents) => ({ ...response, documents }),
            KNOWLEDGE_LIST_MAX_LIMIT
        );
    }

    updateCollectionById(
        id: number,
        body: Partial<CreateCollectionDtoResponse>
    ): Observable<CreateCollectionDtoResponse> {
        return this.http.patch<CreateCollectionDtoResponse>(`${this.apiUrl}${id}/`, body);
    }

    /** Lists what an export file brings in that the user should review before importing it. */
    inspect(file: File): Observable<InspectResult> {
        const formData = new FormData();
        formData.append('file', file);
        return this.http.post<InspectResult>(`${this.apiUrl}import/inspect/`, formData);
    }

    deleteCollectionById(id: number): Observable<DeleteCollectionResponse> {
        return this.http.delete<DeleteCollectionResponse>(`${this.apiUrl}${id}/`);
    }
}
