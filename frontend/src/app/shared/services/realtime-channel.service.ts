import { HttpClient, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { map, Observable, Subject } from 'rxjs';

import { ConfigService } from '../../services/config';
import {
    CreateRealtimeChannelRequest,
    CreateTwilioChannelRequest,
    RealtimeChannel,
    TwilioChannel,
    UpdateRealtimeChannelRequest,
    UpdateTwilioChannelRequest,
} from '../models/realtime-voice/realtime-channel.model';

interface ApiListResponse<T> {
    results: T[];
}

export interface TwilioPhoneNumber {
    sid: string;
    phone_number: string;
    friendly_name: string;
    voice_url: string | null;
}

@Injectable({ providedIn: 'root' })
export class RealtimeChannelService {
    private http = inject(HttpClient);
    private configService = inject(ConfigService);
    private headers = new HttpHeaders({ 'Content-Type': 'application/json' });

    readonly channelsChanged$ = new Subject<void>();

    private get channelUrl(): string {
        return this.configService.apiUrl + 'realtime-channels/';
    }

    private get twilioChannelUrl(): string {
        return this.configService.apiUrl + 'twilio-channels/';
    }

    getChannels(): Observable<RealtimeChannel[]> {
        return this.http
            .get<ApiListResponse<RealtimeChannel>>(this.channelUrl, { headers: this.headers })
            .pipe(map((r) => r.results));
    }

    createChannel(data: CreateRealtimeChannelRequest): Observable<RealtimeChannel> {
        return this.http.post<RealtimeChannel>(this.channelUrl, data, { headers: this.headers });
    }

    updateChannel(data: UpdateRealtimeChannelRequest): Observable<RealtimeChannel> {
        return this.http.patch<RealtimeChannel>(`${this.channelUrl}${data.id}/`, data, { headers: this.headers });
    }

    deleteChannel(id: number): Observable<void> {
        return this.http.delete<void>(`${this.channelUrl}${id}/`, { headers: this.headers });
    }

    createTwilioChannel(data: CreateTwilioChannelRequest): Observable<TwilioChannel> {
        return this.http.post<TwilioChannel>(this.twilioChannelUrl, data, { headers: this.headers });
    }

    updateTwilioChannel(data: UpdateTwilioChannelRequest): Observable<TwilioChannel> {
        return this.http.patch<TwilioChannel>(`${this.twilioChannelUrl}${data.channel}/`, data, {
            headers: this.headers,
        });
    }

    getPhoneNumbersForChannel(sid: string, authTokenSecretId: number): Observable<TwilioPhoneNumber[]> {
        const params = new HttpParams().set('sid', sid).set('auth_token_secret_id', authTokenSecretId);

        return this.http
            .get<ApiListResponse<TwilioPhoneNumber>>(`${this.twilioChannelUrl}phone-numbers/`, {
                headers: this.headers,
                params: params,
            })
            .pipe(map((r) => r.results));
    }

    configureWebhook(phoneSid: string, channelToken: string): Observable<{ webhook_url: string }> {
        return this.http.post<{ webhook_url: string }>(
            this.configService.apiUrl + 'twilio/configure-webhook/',
            { phone_sid: phoneSid, channel_token: channelToken },
            { headers: this.headers }
        );
    }
}
