import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';
import { PluginStoreListing, PluginStoreQuery } from '../models/market.model';

/** The plugins the market sources list (`/api/admin/plugin-store/`), as their last good sync stored them. SuperAdmin. */
@Injectable({ providedIn: 'root' })
export class PluginStoreApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    listListings(query: PluginStoreQuery): Observable<ApiGetRequest<PluginStoreListing>> {
        const params = new HttpParams().set('page', String(query.page)).set('page_size', String(query.pageSize));
        return this.http.get<ApiGetRequest<PluginStoreListing>>(`${this.configService.apiUrl}admin/plugin-store/`, {
            params,
        });
    }
}
