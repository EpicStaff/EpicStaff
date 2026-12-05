import { HttpClient, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import {
    BinnedWebhookTrigger,
    isWebhookSourceMode,
    WebhookTriggerDraft,
    WebhookTriggerModel,
    WebhookTriggerPayload,
} from '@shared/models';
import { CountedPage, fetchAllPages } from '@shared/utils';
import { map, Observable, Subject, tap } from 'rxjs';

import { ConfigService } from '../../../services/config';

/**
 * Why a trigger node's Online / Offline switch goes no further: switching the trigger edits its trigger nodes, which
 * needs the Run permission on the flow the node is in.
 */
export const WEBHOOK_TRIGGER_SWITCH_NEEDS_FLOWS_USE_MESSAGE =
    "You can't take this trigger online or offline because you don't have the Run permission on this flow.";

interface ApiListResponse<T> {
    results: T[];
}

@Injectable({ providedIn: 'root' })
export class WebhookTriggerService {
    private http = inject(HttpClient);
    private configService = inject(ConfigService);
    private headers = new HttpHeaders({ 'Content-Type': 'application/json' });

    /** Emits whenever a trigger is created/updated/deleted, so lists can refresh. */
    readonly changed$ = new Subject<void>();

    private get apiUrl(): string {
        return this.configService.apiUrl + 'webhook-triggers/';
    }

    list(): Observable<WebhookTriggerModel[]> {
        return this.http
            .get<ApiListResponse<WebhookTriggerModel>>(this.apiUrl, { headers: this.headers })
            .pipe(map((r) => r.results));
    }

    getById(id: number): Observable<WebhookTriggerModel> {
        return this.http.get<WebhookTriggerModel>(`${this.apiUrl}${id}/`, { headers: this.headers });
    }

    /**
     * Every trigger of the org in the recycle bin (the bin list is paged; this reads all its pages): a node
     * may still link to one until it's purged.
     */
    listInRecycleBin(): Observable<BinnedWebhookTrigger[]> {
        return fetchAllPages((limit, offset) =>
            this.http.get<CountedPage<BinnedWebhookTrigger>>(`${this.apiUrl}recycle-bin/`, {
                headers: this.headers,
                params: new HttpParams().set('limit', limit).set('offset', offset),
            })
        ).pipe(map((entries) => entries.map(({ id, name }) => ({ id, name }))));
    }

    create(trigger: WebhookTriggerDraft): Observable<WebhookTriggerModel> {
        return this.http
            .post<WebhookTriggerModel>(this.apiUrl, this.toPayload(trigger), { headers: this.headers })
            .pipe(tap(() => this.changed$.next()));
    }

    update(id: number, trigger: WebhookTriggerDraft): Observable<WebhookTriggerModel> {
        return this.http
            .patch<WebhookTriggerModel>(`${this.apiUrl}${id}/`, this.toPayload(trigger), { headers: this.headers })
            .pipe(tap(() => this.changed$.next()));
    }

    /**
     * Takes the trigger online or offline, sending only `is_enabled`. Returns the trigger as it is now: an ngrok one
     * taken offline comes back with `live_url: null`, and back online may get a different address.
     */
    setEnabled(id: number, isEnabled: boolean): Observable<WebhookTriggerModel> {
        const payload: Pick<WebhookTriggerPayload, 'is_enabled'> = { is_enabled: isEnabled };
        return this.http
            .patch<WebhookTriggerModel>(`${this.apiUrl}${id}/`, payload, { headers: this.headers })
            .pipe(tap(() => this.changed$.next()));
    }

    /**
     * Stops the trigger answering on its old URL (`legacy_url`); cannot be undone. Returns the trigger as it is now,
     * with `legacy_url: null`. Repeating it on a stopped trigger is harmless. The answer may carry
     * `telegram_registration_warning`, which the caller shows (`showTelegramRegistrationWarning`), as for `update()`.
     */
    stopLegacyUrl(id: number): Observable<WebhookTriggerModel> {
        return this.http
            .post<WebhookTriggerModel>(`${this.apiUrl}${id}/stop-legacy-url/`, null, { headers: this.headers })
            .pipe(tap(() => this.changed$.next()));
    }

    delete(id: number): Observable<void> {
        return this.http
            .delete<void>(`${this.apiUrl}${id}/`, { headers: this.headers })
            .pipe(tap(() => this.changed$.next()));
    }

    // A draft is a trigger model with optional fields, so it may still carry read-only ones: pick the
    // writable fields instead of echoing them back. Absent auth keys stay
    // absent: the backend only touches the trigger's auth when one of them is sent. A direct trigger
    // has no settings, and the backend refuses `ngrok_config` on it, so only an ngrok trigger sends one.
    // The allowed senders go as a pair, and only for a mode the app writes (`isWebhookSourceMode`): the backend refuses
    // entries outside `list`. Any other mode, or none, sends neither field, so the backend keeps what it has and a save
    // can never widen who may send. `is_enabled` is sent only when the draft carries it (the user chose a state), so a
    // save that did not touch the switch keeps the stored state.
    private toPayload(trigger: WebhookTriggerDraft): WebhookTriggerPayload {
        const payload: WebhookTriggerPayload = {
            path: trigger.path,
            provider_type: trigger.provider_type,
        };
        if (trigger.provider_type === 'ngrok') payload.ngrok_config = trigger.ngrok_config;
        if (trigger.auth_kind !== undefined) payload.auth_kind = trigger.auth_kind;
        if (trigger.auth_secret_id !== undefined) payload.auth_secret_id = trigger.auth_secret_id;
        if (trigger.is_enabled !== undefined) payload.is_enabled = trigger.is_enabled;
        if (isWebhookSourceMode(trigger.source_mode)) {
            const isList = trigger.source_mode === 'list';
            payload.source_mode = trigger.source_mode;
            payload.allowed_source_cidrs = isList ? [...(trigger.allowed_source_cidrs ?? [])] : [];
        }
        return payload;
    }
}
