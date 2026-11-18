import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';
import { MarketSource, MarketSourceCreateRequest, MarketSourcePreview } from '../models/market.model';

/**
 * SuperAdmin market sources (`/api/admin/plugin-market-sources/**`): deployment-wide, so the org interceptor sends no
 * org header here.
 */
@Injectable({ providedIn: 'root' })
export class MarketSourcesApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    private get baseUrl(): string {
        return `${this.configService.apiUrl}admin/plugin-market-sources/`;
    }

    listSources(): Observable<MarketSource[]> {
        return this.http.get<MarketSource[]>(this.baseUrl);
    }

    /** Reads the market at `url` and says who it is and which key signed it. Saves nothing. */
    previewSource(url: string): Observable<MarketSourcePreview> {
        return this.http.post<MarketSourcePreview>(`${this.baseUrl}preview/`, { url });
    }

    /**
     * Adds the market, pinning the previewed key; answers 201 with the source. 409 `market_key_changed` when the market
     * no longer signs with that key.
     */
    createSource(request: MarketSourceCreateRequest): Observable<MarketSource> {
        return this.http.post<MarketSource>(this.baseUrl, request);
    }

    /** Removes the source and the plugins it listed. */
    removeSource(sourceId: number): Observable<void> {
        return this.http.delete<void>(this.sourceUrl(sourceId));
    }

    /** Reads the market again; a market that fails answers 200 with the source `failing`, not an HTTP error. */
    syncSource(sourceId: number): Observable<MarketSource> {
        return this.http.post<MarketSource>(`${this.sourceUrl(sourceId)}sync/`, null);
    }

    private sourceUrl(sourceId: number): string {
        return `${this.baseUrl}${sourceId}/`;
    }
}
