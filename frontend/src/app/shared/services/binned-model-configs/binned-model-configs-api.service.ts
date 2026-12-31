import { HttpClient, HttpContext, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { fetchAllPages } from '@shared/utils';
import { map, Observable } from 'rxjs';

import { SKIP_FORBIDDEN_RELOAD } from '../../../core/interceptors/skip-forbidden-reload.context';
import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';

/** The model configuration types with a recycle bin. Ids overlap across them. */
export type BinnedModelConfigKind = 'llm' | 'embedding' | 'decision' | 'openai' | 'elevenlabs' | 'gemini';

/** A model configuration in the recycle bin, as its bin list names it. Its links stay until it's purged. */
export interface BinnedModelConfig {
    id: number;
    name: string;
}

const LIST_PATHS: Record<BinnedModelConfigKind, string> = {
    llm: 'llm-configs/',
    embedding: 'embedding-configs/',
    decision: 'decision-configs/',
    openai: 'openai-realtime-configs/',
    elevenlabs: 'elevenlabs-realtime-configs/',
    gemini: 'gemini-realtime-configs/',
};

@Injectable({ providedIn: 'root' })
export class BinnedModelConfigsApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** Every configuration of the kind in the org's recycle bin (the bin list is paged; this reads all its pages). */
    getBinnedConfigs(kind: BinnedModelConfigKind): Observable<BinnedModelConfig[]> {
        // Every model picker asks for this, whatever the viewer's role: a 403 is no sign of stale permissions.
        const context = new HttpContext().set(SKIP_FORBIDDEN_RELOAD, true);
        return fetchAllPages((limit, offset) =>
            this.http.get<ApiGetRequest<BinnedModelConfig>>(
                `${this.configService.apiUrl}${LIST_PATHS[kind]}recycle-bin/`,
                { context, params: new HttpParams().set('limit', limit).set('offset', offset) }
            )
        ).pipe(map((entries) => entries.map(({ id, name }) => ({ id, name }))));
    }
}
