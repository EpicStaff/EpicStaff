import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';
import {
    MarketKeyConfirmRequest,
    MarketPreviewRequest,
    MarketReadTokenRequest,
    MarketSource,
    MarketSourceCreateRequest,
    MarketSourcePreview,
    MarketSourceUpdateRequest,
} from '../models/market.model';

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

    /** One source as it is now: how its sync is going is `sync.activity`. 404 `market_source_not_found` once removed. */
    getSource(sourceId: number): Observable<MarketSource> {
        return this.http.get<MarketSource>(this.sourceUrl(sourceId));
    }

    /**
     * Reads the market at `url` and says who it is, which key signed it and which keys it lists. Saves nothing, the
     * token and the CA certificates included. 502 `market_access_denied` when the market is private and the token is
     * missing or refused; 400 `market_internal_network_disabled` for a market on the internal network while the server
     * does not allow such markets.
     */
    previewSource(request: MarketPreviewRequest): Observable<MarketSourcePreview> {
        return this.http.post<MarketSourcePreview>(`${this.baseUrl}preview/`, request);
    }

    /**
     * Adds the market, pinning the previewed key and proposing the other keys it lists, and queues its first sync;
     * answers 201 with the source. 409 `market_key_changed` when the market no longer signs with that key; 502
     * `market_access_denied` when the market refuses the read token.
     */
    createSource(request: MarketSourceCreateRequest): Observable<MarketSource> {
        return this.http.post<MarketSource>(this.baseUrl, request);
    }

    /**
     * Changes the source's update policy, whether it offers beta versions, whether it is on the internal network, or its
     * CA certificates; answers 200 with the source. A new policy takes effect at the next sync, and an upgrade already
     * started goes on; offering beta versions or not shows in the Store at once (no sync needed); a network
     * change queues a sync (`sync.activity` `queued`). 400 `market_internal_network_disabled` for marking the source or
     * giving it certificates while the server does not allow markets on the internal network; 404
     * `market_source_not_found` once removed.
     */
    updateSource(sourceId: number, request: MarketSourceUpdateRequest): Observable<MarketSource> {
        return this.http.patch<MarketSource>(this.sourceUrl(sourceId), request);
    }

    /**
     * Sets the source's read token, replacing any it had, and queues a sync; answers 200 with the source. The token is
     * never sent back. 404 `market_source_not_found` once removed.
     */
    setReadToken(sourceId: number, readToken: string): Observable<MarketSource> {
        const body: MarketReadTokenRequest = { read_token: readToken };
        return this.http.put<MarketSource>(this.readTokenUrl(sourceId), body);
    }

    /** Removes the source's read token, if any, and queues a sync; answers 200 with the source. */
    removeReadToken(sourceId: number): Observable<MarketSource> {
        return this.http.delete<MarketSource>(this.readTokenUrl(sourceId));
    }

    /**
     * Trusts a key the market proposed and queues a sync; answers 200 with the source, the key moved from
     * `proposed_keys` to `pinned_keys`. 409 `market_key_changed` when the market no longer proposes that key.
     */
    confirmKey(sourceId: number, publicKey: string): Observable<MarketSource> {
        const body: MarketKeyConfirmRequest = { public_key: publicKey };
        return this.http.post<MarketSource>(`${this.sourceUrl(sourceId)}keys/confirm/`, body);
    }

    /** Removes the source and the plugins it listed. */
    removeSource(sourceId: number): Observable<void> {
        return this.http.delete<void>(this.sourceUrl(sourceId));
    }

    /**
     * Queues a sync and answers 202 with the source, its `sync.activity` `queued` or `running`; a background worker
     * reads the market, so how it ended shows on the source later (`getSource`). Asking again while a sync is queued or
     * running queues nothing more.
     */
    syncSource(sourceId: number): Observable<MarketSource> {
        return this.http.post<MarketSource>(`${this.sourceUrl(sourceId)}sync/`, null);
    }

    private sourceUrl(sourceId: number): string {
        return `${this.baseUrl}${sourceId}/`;
    }

    private readTokenUrl(sourceId: number): string {
        return `${this.sourceUrl(sourceId)}read-token/`;
    }
}
