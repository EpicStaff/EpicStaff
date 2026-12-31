import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../services/config';

export interface RealtimeModel {
    name: string;
    /** The last day the provider serves the model (ISO 8601 date); null when none is announced. */
    shutdown_date: string | null;
}

export interface RealtimeProviderModels {
    models: RealtimeModel[];
    default_model: string | null;
}

export interface OpenAIRealtimeModels extends RealtimeProviderModels {
    transcription_models: RealtimeModel[];
    default_transcription_model: string | null;
}

export interface RealtimeModelsMap {
    openai: OpenAIRealtimeModels;
    elevenlabs: RealtimeProviderModels;
    gemini: RealtimeProviderModels;
}

@Injectable({ providedIn: 'root' })
export class RealtimeModelsService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** The models a voice config can use, by provider. Not cached: the server drops a model past its shutdown date. */
    getModels(): Observable<RealtimeModelsMap> {
        return this.http.get<RealtimeModelsMap>(this.configService.apiUrl + 'realtime-models/');
    }
}
