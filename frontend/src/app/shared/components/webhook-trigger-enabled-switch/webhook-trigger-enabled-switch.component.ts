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
    Signal,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { isWebhookTriggerOffline, WebhookTriggerModel, webhookTriggerName } from '@shared/models';
import { EMPTY, filter, finalize, Observable, of, switchMap } from 'rxjs';

import { wasHandledByForbiddenInterceptor } from '../../../core/interceptors/forbidden-interceptor-handled.util';
import { ToastService } from '../../../services/notifications';
import { WebhookTriggerService } from '../../services/webhook-trigger/webhook-trigger.service';
import { escapeHtml } from '../../utils/escape-html.util';
import { isFocusLost } from '../../utils/focus.util';
import { extractHttpErrorMessage } from '../../utils/http-error.util';
import { isClientError } from '../../utils/http-status.util';
import { showTelegramRegistrationWarning } from '../../utils/telegram-registration-warning.util';
import { ConfirmationDialogService } from '../cofirm-dialog/confimation-dialog.service';
import { ToggleSwitchComponent } from '../form-controls/toggle-switch/toggle-switch.component';

const SWITCH_FAILED_MESSAGE = 'Failed to switch the trigger.';
const LABEL = 'Online';
const OFFLINE_CONSEQUENCE = 'Senders will get 404 until you turn it back on.';
const OFFLINE_NGROK_CONSEQUENCE = 'Its ngrok tunnel closes and may get a new address when reopened.';
/** Why the switch is disabled, in the words the card uses for a refused switch. */
const CANNOT_SWITCH_REASON =
    "You can't take this trigger online or offline because you don't have the Update permission on webhook triggers.";

/** Whether a pressed switch may go on; if not, why (null: already explained elsewhere). */
export type WebhookTriggerSwitchDecision = { allowed: true } | { allowed: false; reason: string | null };
/** Asked when the switch is pressed, before any confirmation: lets the host refuse with a reason. Emits once. */
export type WebhookTriggerSwitchCheck = (triggerId: number) => Observable<WebhookTriggerSwitchDecision>;

const SWITCH_ALLOWED: WebhookTriggerSwitchDecision = { allowed: true };

/**
 * The Online / Offline switch of a webhook trigger: a visible "Online" label (unless hidden) and the switch, inline. It
 * always shows the state the backend has: a press asks (going offline only), sends the change, and the switch moves
 * once the backend has confirmed it, as a channel's Enabled / Disabled badge changes only once its dialog is saved.
 *
 * A refusal or a failure is not rendered here but exposed as `errorMessage`, so that the host puts it where its
 * layout has room (the trigger card: under its header, not in the button row the switch sits in). The host renders it
 * with `role="alert"`.
 */
@Component({
    selector: 'app-webhook-trigger-enabled-switch',
    imports: [ToggleSwitchComponent, MatTooltip],
    templateUrl: './webhook-trigger-enabled-switch.component.html',
    styleUrls: ['./webhook-trigger-enabled-switch.component.scss'],
})
export class WebhookTriggerEnabledSwitchComponent {
    readonly trigger = input.required<WebhookTriggerModel>();
    /** Off: the state is shown but cannot be changed; `disabledReason` says why. */
    readonly canSwitch = input<boolean>(false);
    /** Asked before the confirmation, for a refusal the backend would give that `canSwitch` cannot know up front. */
    readonly switchCheck = input<WebhookTriggerSwitchCheck | null>(null);
    /** Why the switch is disabled (`canSwitch` off); null: the user lacks the Update permission on webhook triggers. */
    readonly disabledReason = input<string | null>(null);
    /**
     * A last sentence for the question asked before going offline, for what the host's context adds: a node panel says
     * that the trigger is shared and the change is not waiting for the flow's Save.
     */
    readonly offlineConfirmationNote = input<string | null>(null);
    /**
     * Shows the visible "Online" label. Off where the switch's place says what it is (a trigger card's URL row): its
     * tooltip then starts with "Online"; its accessible name names the trigger either way.
     */
    readonly showLabel = input<boolean>(true);
    /**
     * What a press does beyond the state, e.g. that it applies at once and to everything using the trigger: in the
     * switch's tooltip, which also describes it for assistive technology, while the switch can be used.
     */
    readonly hint = input<string | null>(null);
    /** The trigger as the backend returned it after the switch. */
    readonly switched = output<WebhookTriggerModel>();

    private readonly toggle = viewChild.required(ToggleSwitchComponent);

    protected readonly isOnline = computed(() => !isWebhookTriggerOffline(this.trigger()));
    protected readonly ariaLabel = computed(() => `${webhookTriggerName(this.trigger())} online`);
    /** From the press until the change is answered, refused or cancelled: a second press starts nothing. */
    protected readonly isSwitching = signal(false);
    /** Cleared when another trigger is shown: the host may reuse this component for it. */
    private readonly errorState = linkedSignal<number | undefined, string | null>({
        source: () => this.trigger().id,
        computation: () => null,
    });
    /** Why the last press changed nothing, for the host to show; null when there is nothing to say. */
    readonly errorMessage: Signal<string | null> = this.errorState.asReadonly();

    protected readonly cannotSwitchReason = computed(() => this.disabledReason() ?? CANNOT_SWITCH_REASON);
    protected readonly label = LABEL;
    /**
     * The switch's own tooltip, which is also its accessible description: the hidden label, and the hint, while the
     * switch can be used (null: its name). While disabled, the reason: the disabled switch takes neither the pointer
     * nor the focus, so this tooltip is never shown (the wrapper's shows the reason on hover) and only tells a screen
     * reader why, with no visible line. Through the tooltip, not an `aria-describedby` of our own, because the tooltip
     * already manages that attribute and a second writer would drop its reference.
     */
    protected readonly switchTooltip = computed<string | null>(() => {
        if (!this.canSwitch()) return this.cannotSwitchReason();
        const parts = [this.showLabel() ? null : LABEL, this.hint()].filter((part): part is string => !!part);
        return parts.length > 0 ? parts.join('. ') : null;
    });

    private readonly service = inject(WebhookTriggerService);
    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly document = inject(DOCUMENT);
    private readonly injector = inject(Injector);
    private readonly destroyRef = inject(DestroyRef);

    protected onToggled(requestedOnline: boolean): void {
        // The switch flips itself on a press; it shows the stored state again until the backend confirms a change.
        this.toggle().writeValue(this.isOnline());
        const trigger = this.trigger();
        const id = trigger.id;
        if (id == null || this.isSwitching() || !this.canSwitch() || requestedOnline === this.isOnline()) return;
        this.isSwitching.set(true);
        this.errorState.set(null);
        const check$ = this.switchCheck()?.(id) ?? of(SWITCH_ALLOWED);
        check$
            .pipe(
                switchMap((decision) => {
                    if (!decision.allowed) {
                        this.showErrorFor(id, decision.reason);
                        return EMPTY;
                    }
                    return requestedOnline
                        ? this.service.setEnabled(id, true)
                        : this.confirmAndTakeOffline(trigger, id);
                }),
                finalize(() => {
                    this.isSwitching.set(false);
                    this.keepFocusOnSwitch();
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (updated) => this.onSwitched(updated),
                error: (error: unknown) => this.showErrorFor(id, describeSwitchError(error)),
            });
    }

    private confirmAndTakeOffline(trigger: WebhookTriggerModel, id: number): Observable<WebhookTriggerModel> {
        const sentences =
            trigger.provider_type === 'ngrok'
                ? [OFFLINE_CONSEQUENCE, OFFLINE_NGROK_CONSEQUENCE]
                : [OFFLINE_CONSEQUENCE];
        const note = this.offlineConfirmationNote();
        if (note) sentences.push(note);
        return this.confirmationDialog
            .confirm({
                title: 'Take this trigger offline?',
                // The dialog renders the message as HTML: a host's note is escaped like any text put into it.
                message: sentences.map(escapeHtml).join(' '),
                confirmText: 'Take offline',
                type: 'warning',
            })
            .pipe(
                filter((result) => result === true),
                switchMap(() => this.service.setEnabled(id, false))
            );
    }

    /** Said in a toast, as the other card actions say theirs; the backend's answer may also carry a Telegram warning. */
    private onSwitched(updated: WebhookTriggerModel): void {
        const state = isWebhookTriggerOffline(updated) ? 'offline' : 'online';
        this.toastService.success(`${webhookTriggerName(updated)} is ${state}.`);
        showTelegramRegistrationWarning(this.toastService, updated);
        this.switched.emit(updated);
    }

    /**
     * The switch stays focusable while busy, so the focus normally stays on it; where it fell to the page meanwhile (a
     * press that did not focus it, as a mouse press in some browsers, so the confirmation had nothing to give it back
     * to), it is put back on the switch. A focus the user moved elsewhere is left there.
     */
    private keepFocusOnSwitch(): void {
        // Also reached when the card goes away mid-change: then there is no switch to focus.
        if (this.destroyRef.destroyed) return;
        afterNextRender(
            () => {
                if (isFocusLost(this.document)) this.toggle().focus();
            },
            { injector: this.injector }
        );
    }

    /** An answer about a trigger no longer shown (the host switched to another) is not put under that one. */
    private showErrorFor(triggerId: number, message: string | null): void {
        if (this.trigger().id === triggerId) this.errorState.set(message);
    }
}

/** Null when the app's 403 handling has already shown the server's message: it is not repeated here. */
function describeSwitchError(error: unknown): string | null {
    if (wasHandledByForbiddenInterceptor(error)) return null;
    if (error instanceof HttpErrorResponse && isClientError(error)) {
        return extractHttpErrorMessage(error, SWITCH_FAILED_MESSAGE);
    }
    return SWITCH_FAILED_MESSAGE;
}
