import { DOCUMENT } from '@angular/common';
import { inject, Injectable } from '@angular/core';
import { toObservable } from '@angular/core/rxjs-interop';
import {
    defer,
    distinctUntilChanged,
    EMPTY,
    fromEvent,
    map,
    Observable,
    startWith,
    Subscription,
    switchMap,
} from 'rxjs';

import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { SseTicketService } from '../../../services/auth/sse-ticket.service';
import { ApprovalLiveUpdate, ApprovalStreamEvent } from '../models/approval-request.model';
import { ApprovalsApiService } from './approvals-api.service';

const BASE_RECONNECT_DELAY_MS = 1000;
const MAX_RECONNECT_DELAY_MS = 30_000;

/**
 * The approvals stream of the active org: reopened when the org changes, closed when the subscriber leaves.
 * It is also closed while the tab is hidden, to free one of the browser's six HTTP/1.1 connections per origin.
 */
@Injectable({ providedIn: 'root' })
export class ApprovalLiveUpdatesService {
    private readonly activeOrg = inject(ActiveOrgService);
    private readonly sseTicket = inject(SseTicketService);
    private readonly approvalsApi = inject(ApprovalsApiService);
    private readonly document = inject(DOCUMENT);
    private readonly activeOrgIds = toObservable(this.activeOrg.activeOrgId);

    /** Emits `resync` on every `ready`: events sent before the stream was ready are lost, so the list is read again. */
    watch(): Observable<ApprovalLiveUpdate> {
        return defer(() => this.activeOrgIds.pipe(startWith(this.activeOrg.activeOrgId()))).pipe(
            distinctUntilChanged(),
            switchMap((orgId) =>
                orgId === null
                    ? EMPTY
                    : this.isVisible().pipe(switchMap((visible) => (visible ? this.follow(orgId) : EMPTY)))
            )
        );
    }

    private isVisible(): Observable<boolean> {
        return fromEvent(this.document, 'visibilitychange').pipe(
            startWith(null),
            map(() => !this.document.hidden),
            distinctUntilChanged()
        );
    }

    /** Every (re)connect takes a fresh ticket: a ticket is single-use. */
    private follow(orgId: number): Observable<ApprovalLiveUpdate> {
        return new Observable<ApprovalLiveUpdate>((subscriber) => {
            let source: EventSource | null = null;
            let ticketSubscription: Subscription | null = null;
            let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
            let failures = 0;

            const scheduleReconnect = (): void => {
                const exponential = BASE_RECONNECT_DELAY_MS * 2 ** failures;
                const delay = Math.min(exponential + Math.random() * 0.1 * exponential, MAX_RECONNECT_DELAY_MS);
                failures++;
                reconnectTimer = setTimeout(() => {
                    reconnectTimer = null;
                    connect();
                }, delay);
            };

            const open = (ticket: string): void => {
                const stream = new EventSource(this.approvalsApi.streamUrl(orgId, ticket));
                source = stream;
                stream.addEventListener('ready', () => {
                    failures = 0;
                    subscriber.next({ kind: 'resync' });
                });
                stream.addEventListener('approval', (event: MessageEvent<string>) => {
                    subscriber.next({ kind: 'approval', event: JSON.parse(event.data) as ApprovalStreamEvent });
                });
                stream.onerror = () => {
                    stream.close();
                    source = null;
                    scheduleReconnect();
                };
            };

            const connect = (): void => {
                ticketSubscription?.unsubscribe();
                ticketSubscription = this.sseTicket.fetchTicket().subscribe({
                    next: (ticket) => open(ticket),
                    error: () => scheduleReconnect(),
                });
            };

            connect();
            return () => {
                ticketSubscription?.unsubscribe();
                if (reconnectTimer) clearTimeout(reconnectTimer);
                source?.close();
            };
        });
    }
}
