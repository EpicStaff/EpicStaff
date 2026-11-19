import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';
import { PluginStoreInstallRequest } from '../models/market.model';
import { PackageReview } from '../models/plugin-admin.model';
import {
    PluginStoreFacets,
    PluginStoreListing,
    PluginStorePlugin,
    PluginStoreQuery,
} from '../models/plugin-store.model';

/**
 * The plugins the market sources list, as their last good sync stored them: browsed by anyone in the organization
 * (`/api/plugin-store/`), installed by a SuperAdmin (`/api/admin/plugin-store/install/`).
 */
@Injectable({ providedIn: 'root' })
export class PluginStoreApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** One page of the listings that match; an empty search or a `false` filter is left out. */
    list(query: PluginStoreQuery): Observable<ApiGetRequest<PluginStoreListing>> {
        let params = new HttpParams().set('page', String(query.page)).set('page_size', String(query.pageSize));
        if (query.q) params = params.set('q', query.q);
        if (query.source !== null) params = params.set('source', String(query.source));
        if (query.category !== null) params = params.set('category', query.category);
        if (query.installed) params = params.set('installed', 'true');
        if (query.inMyOrg) params = params.set('in_my_org', 'true');
        return this.http.get<ApiGetRequest<PluginStoreListing>>(this.storeUrl(), { params });
    }

    facets(): Observable<PluginStoreFacets> {
        return this.http.get<PluginStoreFacets>(`${this.storeUrl()}facets/`);
    }

    plugin(sourceId: number, identifier: string): Observable<PluginStorePlugin> {
        return this.http.get<PluginStorePlugin>(`${this.storeUrl()}${sourceId}/${encodeURIComponent(identifier)}/`);
    }

    /**
     * Downloads the release from its market and stores it as a pending package, as an upload does; answers with its
     * review. Nothing is installed until the review is approved. SuperAdmin.
     */
    install(request: PluginStoreInstallRequest): Observable<PackageReview> {
        return this.http.post<PackageReview>(`${this.configService.apiUrl}admin/plugin-store/install/`, request);
    }

    private storeUrl(): string {
        return `${this.configService.apiUrl}plugin-store/`;
    }
}
