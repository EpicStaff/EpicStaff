import { HttpClient, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import {
    ActionCode,
    BulkDeleteOptions,
    BulkDeleteResponse,
    DecisionConfig,
    DecisionConfigWrite,
    ResourceCode,
} from '@shared/models';
import { bulkDeleteParams } from '@shared/utils';
import { map, Observable } from 'rxjs';

import { withPermission } from '../../../core/http/permission-context';
import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';

@Injectable({ providedIn: 'root' })
export class DecisionConfigService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);
    private readonly headers = new HttpHeaders({ 'Content-Type': 'application/json' });

    private get apiUrl(): string {
        return this.configService.apiUrl + 'decision-configs/';
    }

    getAll(): Observable<DecisionConfig[]> {
        return this.http
            .get<ApiGetRequest<DecisionConfig>>(this.apiUrl, {
                headers: this.headers,
                params: new HttpParams().set('limit', '1000'),
                context: withPermission<ApiGetRequest<DecisionConfig>>(ResourceCode.LlmConfigs, ActionCode.Read, {
                    count: 0,
                    next: null,
                    previous: null,
                    results: [],
                }),
            })
            .pipe(map((response) => response.results));
    }

    create(data: DecisionConfigWrite): Observable<DecisionConfig> {
        return this.http.post<DecisionConfig>(this.apiUrl, data, { headers: this.headers });
    }

    update(id: number, data: Partial<DecisionConfigWrite>): Observable<DecisionConfig> {
        return this.http.patch<DecisionConfig>(`${this.apiUrl}${id}/`, data, { headers: this.headers });
    }

    bulkDelete(ids: number[], options: BulkDeleteOptions = {}): Observable<BulkDeleteResponse> {
        return this.http.post<BulkDeleteResponse>(
            `${this.apiUrl}bulk-delete/`,
            { ids },
            { params: bulkDeleteParams(options) }
        );
    }
}
