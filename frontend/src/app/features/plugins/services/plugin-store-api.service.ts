import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';
import { PluginStoreInstallRequest, PluginStoreListing, PluginStoreQuery } from '../models/market.model';
import { PackageReview } from '../models/plugin-admin.model';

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

    /**
     * Downloads the release from its market and stores it as a pending package, as an upload does; answers with its
     * review. Nothing is installed until the review is approved.
     */
    install(request: PluginStoreInstallRequest): Observable<PackageReview> {
        return this.http.post<PackageReview>(`${this.configService.apiUrl}admin/plugin-store/install/`, request);
    }
}
