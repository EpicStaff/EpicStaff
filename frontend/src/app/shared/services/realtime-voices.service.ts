import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable, retry, shareReplay } from 'rxjs';

import { ConfigService } from '../../services/config';

export interface RealtimeVoice {
    id: string;
    name: string;
    description?: string;
}

export interface RealtimeVoicesMap {
    openai: RealtimeVoice[];
    gemini: RealtimeVoice[];
    [provider: string]: RealtimeVoice[];
}

@Injectable({ providedIn: 'root' })
export class RealtimeVoicesService {
    private http = inject(HttpClient);
    private configService = inject(ConfigService);

    private voices$: Observable<RealtimeVoicesMap> | null = null;

    /**
     * The voice catalog by provider, loaded once and shared. A failed load is retried twice; when it still fails
     * the error reaches the subscribers and the next call loads again.
     */
    getVoices(): Observable<RealtimeVoicesMap> {
        if (!this.voices$) {
            this.voices$ = this.http
                .get<RealtimeVoicesMap>(this.configService.apiUrl + 'realtime-voices/')
                .pipe(retry({ count: 2, delay: 1000 }), shareReplay(1));
        }
        return this.voices$;
    }
}
