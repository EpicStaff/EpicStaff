import { DOCUMENT } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    afterNextRender,
    Component,
    computed,
    DestroyRef,
    inject,
    Injector,
    input,
    linkedSignal,
    output,
    signal,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { isWebhookTriggerOffline, WebhookTriggerModel } from '@shared/models';
import { EMPTY, filter, finalize, Observable, of, switchMap } from 'rxjs';

import { wasHandledByForbiddenInterceptor } from '../../../core/interceptors/forbidden-interceptor-handled.util';
import { ToastService } from '../../../services/notifications';
import { WebhookTriggerService } from '../../services/webhook-trigger/webhook-trigger.service';
import { isFocusLost } from '../../utils/focus.util';
import { extractHttpErrorMessage } from '../../utils/http-error.util';
import { isClientError } from '../../utils/http-status.util';
import { showTelegramRegistrationWarning } from '../../utils/telegram-registration-warning.util';
import { ButtonComponent } from '../buttons/button/button.component';
import { ConfirmationDialogService } from '../cofirm-dialog/confimation-dialog.service';
import { CopyButtonComponent } from '../copy-button/copy-button.component';

const STOP_FAILED_MESSAGE = 'Failed to stop the old URL.';
const STOPPED_MESSAGE = 'Old URL stopped.';
const STOP_CONSEQUENCE = 'Senders still using the old URL will get 404.';
/**
 * The backend moves the trigger's Telegram bots to the new URL when it stops the old one. A trigger without auth may
 * have Telegram nodes too, so it gets this sentence as well.
 */
const STOP_TELEGRAM_CONSEQUENCE = 'Telegram bots on this trigger, if any, are registered again at the new URL.';
const STOP_IRREVERSIBLE = 'This cannot be undone.';
const ACTIVE_LABEL = 'Old URL still active';
/** An offline trigger answers 404 on every URL, the old one included, until it is back online. */
const PAUSED_LABEL = 'Old URL paused while the trigger is offline';

/** Whether a pressed "Stop old URL" may go on to the confirmation; if not, why (null: already explained elsewhere). */
export type WebhookLegacyUrlStopDecision = { allowed: true } | { allowed: false; reason: string | null };

/** Asked when "Stop old URL" is pressed, before the confirmation: lets the host refuse with a reason. Emits once. */
export type WebhookLegacyUrlStopCheck = (triggerId: number) => Observable<WebhookLegacyUrlStopDecision>;

/** Something that can take the keyboard focus: a native element or a component with a `focus()` method. */
export interface WebhookLegacyUrlFocusTarget {
    focus(): void;
}

const STOP_ALLOWED: WebhookLegacyUrlStopDecision = { allowed: true };

/**
 * The old URL a trigger created before triggers had their own id still answers on (`legacy_path_route`), with a
 * "Stop old URL" button where the caller lets the user manage the trigger. The address itself (`legacy_url`) is shown
 * while the backend knows the base URL. Renders nothing once the old URL is gone.
 */
@Component({
    selector: 'app-webhook-legacy-url',
    imports: [ButtonComponent, CopyButtonComponent, MatTooltip],
    templateUrl: './webhook-legacy-url.component.html',
    styleUrls: ['./webhook-legacy-url.component.scss'],
})
export class WebhookLegacyUrlComponent {
    readonly trigger = input.required<WebhookTriggerModel>();
    /** Shows "Stop old URL"; off where the trigger is only shown, or the user may not edit it. */
    readonly canStop = input<boolean>(false);
    /** Offers a copy button, for places where the trigger's own URL can be copied too. */
    readonly copyable = input<boolean>(false);
    /**
     * Keeps the address on one line that scrolls sideways (and takes the keyboard focus to do so), for narrow places
     * such as a node panel. Off: the address wraps.
     */
    readonly singleLine = input<boolean>(false);
    readonly variant = input<'block' | 'banner'>('block');
    /**
     * Asked before the confirmation, for a refusal the backend would give that `canStop` cannot know up front (e.g.
     * it depends on the flows using the trigger). Null: every press goes to the confirmation.
     */
    readonly stopCheck = input<WebhookLegacyUrlStopCheck | null>(null);
    /** Gets the keyboard focus after a stop, as the focused Stop button disappears with the old URL line. */
    readonly focusAfterStop = input<WebhookLegacyUrlFocusTarget | null>(null);
    /** The trigger as the backend returned it after the old URL was stopped (its `legacy_path_route` is false). */
    readonly stopped = output<WebhookTriggerModel>();

    protected readonly isOldRouteActive = computed(() => this.trigger().legacy_path_route === true);
    /**
     * Stop stays offered while the trigger is offline: the old URL is only paused then, and comes back with the
     * trigger unless it is stopped.
     */
    protected readonly label = computed(() => (isWebhookTriggerOffline(this.trigger()) ? PAUSED_LABEL : ACTIVE_LABEL));
    /** Null while the backend knows no public base URL, although the old route is on. */
    protected readonly legacyUrl = computed(() => this.trigger().legacy_url ?? null);
    /** From the press until the stop is answered, refused or cancelled: a second press starts nothing. */
    protected readonly isStopping = signal(false);
    /** Cleared when another trigger is shown: the host may reuse this component for it. */
    protected readonly errorMessage = linkedSignal<number | undefined, string | null>({
        source: () => this.trigger().id,
        computation: () => null,
    });

    private readonly service = inject(WebhookTriggerService);
    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly document = inject(DOCUMENT);
    private readonly injector = inject(Injector);
    private readonly destroyRef = inject(DestroyRef);

    protected stop(): void {
        const trigger = this.trigger();
        const id = trigger.id;
        if (id == null || this.isStopping() || !this.canStop()) return;
        this.isStopping.set(true);
        this.errorMessage.set(null);
        const check$ = this.stopCheck()?.(id) ?? of(STOP_ALLOWED);
        check$
            .pipe(
                switchMap((decision) => {
                    if (!decision.allowed) {
                        this.showErrorFor(id, decision.reason);
                        return EMPTY;
                    }
                    return this.confirmAndStop(trigger, id);
                }),
                finalize(() => this.isStopping.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (updated) => this.onStopped(updated),
                error: (error: unknown) => this.showErrorFor(id, this.describeStopError(error)),
            });
    }

    private confirmAndStop(trigger: WebhookTriggerModel, id: number): Observable<WebhookTriggerModel> {
        return this.confirmationDialog
            .confirm({
                title: 'Stop old URL?',
                message: stopConfirmationMessage(trigger),
                confirmText: 'Stop old URL',
                type: 'danger',
            })
            .pipe(
                filter((result) => result === true),
                switchMap(() => this.service.stopLegacyUrl(id))
            );
    }

    private onStopped(updated: WebhookTriggerModel): void {
        this.toastService.success(STOPPED_MESSAGE);
        showTelegramRegistrationWarning(this.toastService, updated);
        this.stopped.emit(updated);
        // The focused Stop button goes with the old URL line; only a focus that fell to the page is moved.
        afterNextRender(
            () => {
                if (isFocusLost(this.document)) this.focusAfterStop()?.focus();
            },
            { injector: this.injector }
        );
    }

    /** An answer about a trigger no longer shown (the host switched to another) is not put under that one. */
    private showErrorFor(triggerId: number, message: string | null): void {
        if (this.trigger().id === triggerId) this.errorMessage.set(message);
    }

    /** Null when the app's 403 handling has already shown the server's message: it is not repeated here. */
    private describeStopError(error: unknown): string | null {
        if (wasHandledByForbiddenInterceptor(error)) return null;
        if (error instanceof HttpErrorResponse && isClientError(error)) {
            return extractHttpErrorMessage(error, STOP_FAILED_MESSAGE);
        }
        return STOP_FAILED_MESSAGE;
    }
}

function stopConfirmationMessage(trigger: WebhookTriggerModel): string {
    const authKind = trigger.auth?.kind;
    const sentences =
        authKind === undefined || authKind === 'telegram'
            ? [STOP_CONSEQUENCE, STOP_TELEGRAM_CONSEQUENCE, STOP_IRREVERSIBLE]
            : [STOP_CONSEQUENCE, STOP_IRREVERSIBLE];
    return sentences.join(' ');
}
