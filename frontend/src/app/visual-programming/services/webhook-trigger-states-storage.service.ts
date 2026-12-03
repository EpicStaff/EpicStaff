import { inject, Injectable, signal } from '@angular/core';
import { ActionCode, isWebhookTriggerOffline, ResourceCode, WebhookTriggerModel } from '@shared/models';
import { StorageService, WebhookTriggerService } from '@shared/services';
import { catchError, EMPTY, merge, startWith, Subject, Subscription, switchMap } from 'rxjs';

import { PermissionsService } from '../../services/auth/permissions.service';

/**
 * Which webhook triggers are online, for the canvas: a webhook or Telegram trigger node holds only its trigger's id, so
 * its "on" dot reads the state here. The states are kept only while a flow canvas is mounted (`attachCanvas()`): the
 * triggers are listed on the first `load()`, again after every change the app makes to one
 * (`WebhookTriggerService.changed$`, e.g. the Online switch of a node panel), and again on the first `load()` after a
 * flow is opened (`attachCanvas()`, `refreshOnNextLoad()`), which catches a switch made in another tab or by another
 * user. Once the last canvas is gone nothing is listed any more, whatever changes elsewhere in the app; the next canvas
 * lists afresh. The state is the trigger's, not the flow's: nothing here touches the flow, so it never makes the flow
 * unsaved.
 */
@Injectable({ providedIn: 'root' })
export class WebhookTriggerStatesStorageService implements StorageService {
    private readonly onlineTriggerIds = signal<ReadonlySet<number>>(new Set());

    private readonly webhookTriggerService = inject(WebhookTriggerService);
    private readonly permissionsService = inject(PermissionsService);
    private subscription: Subscription | null = null;
    /** Lists the triggers again while the list is kept up to date. */
    private readonly relist$ = new Subject<void>();
    private isStale = false;
    /** Flow canvases mounted now: an editor and a version preview, or a diff's two sides, may overlap. */
    private mountedCanvases = 0;

    /** Whether the trigger is listed and online; false for no trigger, an offline one, or one not (yet) listed. */
    isOnline(triggerId: number | null): boolean {
        return triggerId != null && this.onlineTriggerIds().has(triggerId);
    }

    /**
     * A flow canvas was mounted, so a flow was opened: the next `load()` lists the triggers again. Returns what to call
     * when the canvas is destroyed; after the last one, the list stops following changes until a canvas is mounted again.
     */
    attachCanvas(): () => void {
        this.mountedCanvases++;
        this.refreshOnNextLoad();
        let isAttached = true;
        return () => {
            if (!isAttached) return;
            isAttached = false;
            this.mountedCanvases--;
            if (this.mountedCanvases === 0) this.stopListing();
        };
    }

    /**
     * Starts listing the triggers while a canvas is mounted; later calls do nothing, unless a flow was opened since.
     * Listing needs Webhooks:Read: without it nothing is requested (a 403 there makes the app reload the session), and
     * no trigger counts as online.
     */
    load(): void {
        if (this.mountedCanvases === 0) return;
        if (!this.permissionsService.can(ResourceCode.Webhooks, ActionCode.Read)) return;
        const isStale = this.isStale;
        this.isStale = false;
        if (this.subscription) {
            if (isStale) this.relist$.next();
            return;
        }
        this.subscription = merge(this.webhookTriggerService.changed$, this.relist$)
            .pipe(
                startWith(undefined),
                // A newer list cancels the one in flight, so a late older answer cannot bring back a state switched
                // since. A failed list keeps the states shown and the later lists.
                switchMap(() => this.webhookTriggerService.list().pipe(catchError(() => EMPTY)))
            )
            .subscribe((triggers) => this.onlineTriggerIds.set(onlineIds(triggers)));
    }

    /**
     * When another flow is opened in a mounted canvas: the next `load()` (by a trigger node of that flow) lists the
     * triggers again. Nothing is requested for a flow without trigger nodes.
     */
    refreshOnNextLoad(): void {
        this.isStale = true;
    }

    /** On logout or an org switch: forgets the states and drops a list in flight, so the next `load()` starts afresh. */
    clear(): void {
        this.stopListing();
        this.onlineTriggerIds.set(new Set());
    }

    /** Drops the list in flight and stops following changes; the states shown stay until the next list replaces them. */
    private stopListing(): void {
        this.subscription?.unsubscribe();
        this.subscription = null;
        this.isStale = false;
    }
}

function onlineIds(triggers: WebhookTriggerModel[]): ReadonlySet<number> {
    return new Set(
        triggers
            .filter((trigger) => trigger.id != null && !isWebhookTriggerOffline(trigger))
            .map((trigger) => trigger.id!)
    );
}
