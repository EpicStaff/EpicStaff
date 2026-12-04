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
import { ConfirmationDialogService, ToggleSwitchComponent } from '@shared/components';
import { RealtimeChannel } from '@shared/models';
import { RealtimeChannelService } from '@shared/services';
import { extractHttpErrorMessage, isClientError, isFocusLost } from '@shared/utils';
import { filter, finalize, Observable, switchMap } from 'rxjs';

import { wasHandledByForbiddenInterceptor } from '../../../../../core/interceptors/forbidden-interceptor-handled.util';
import { ToastService } from '../../../../../services/notifications';

const SWITCH_FAILED_MESSAGE = 'Failed to switch the channel.';
const LABEL = 'Online';
const CANNOT_SWITCH_REASON =
    "You can't take this channel online or offline because you don't have the Update permission on voice channels.";

/**
 * The Online / Offline switch of a voice channel: a visible "Online" label and the switch, inline. It always shows the
 * state the backend has: a press asks (going offline only), sends the change, and the switch moves once the backend
 * has confirmed it.
 *
 * A refusal or a failure is not rendered here but exposed as `errorMessage`, so that the card puts it under its header
 * rather than in the button row the switch sits in. The host renders it with `role="alert"`.
 */
@Component({
    selector: 'app-channel-enabled-switch',
    imports: [ToggleSwitchComponent, MatTooltip],
    templateUrl: './channel-enabled-switch.component.html',
    styleUrls: ['./channel-enabled-switch.component.scss'],
})
export class ChannelEnabledSwitchComponent {
    readonly channel = input.required<RealtimeChannel>();
    /** Off: the state is shown but cannot be changed; the switch's tooltip says why. */
    readonly canSwitch = input<boolean>(false);
    /** The channel as the backend returned it after the switch. */
    readonly switched = output<RealtimeChannel>();

    private readonly toggle = viewChild.required(ToggleSwitchComponent);

    protected readonly isOnline = computed(() => this.channel().is_enabled);
    protected readonly ariaLabel = computed(() => `${this.channel().name} online`);
    /** From the press until the change is answered or cancelled: a second press starts nothing. */
    protected readonly isSwitching = signal(false);
    /** Cleared when another channel is shown: the host may reuse this component for it. */
    private readonly errorState = linkedSignal<number, string | null>({
        source: () => this.channel().id,
        computation: () => null,
    });
    /** Why the last press changed nothing, for the host to show; null when there is nothing to say. */
    readonly errorMessage: Signal<string | null> = this.errorState.asReadonly();

    /**
     * While disabled, the reason, which also describes the switch for a screen reader (the disabled switch takes no
     * pointer, so the wrapper's tooltip shows it on hover). Null while it can be used: its name.
     */
    protected readonly switchTooltip = computed<string | null>(() => (this.canSwitch() ? null : CANNOT_SWITCH_REASON));
    protected readonly cannotSwitchReason = CANNOT_SWITCH_REASON;
    protected readonly label = LABEL;

    private readonly channelService = inject(RealtimeChannelService);
    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly document = inject(DOCUMENT);
    private readonly injector = inject(Injector);
    private readonly destroyRef = inject(DestroyRef);

    protected onToggled(requestedOnline: boolean): void {
        // The switch flips itself on a press; it shows the stored state again until the backend confirms a change.
        this.toggle().writeValue(this.isOnline());
        if (this.isSwitching() || !this.canSwitch() || requestedOnline === this.isOnline()) return;
        const id = this.channel().id;
        this.isSwitching.set(true);
        this.errorState.set(null);
        const change$ = requestedOnline ? this.setEnabled(id, true) : this.confirmAndTakeOffline(id);
        change$
            .pipe(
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

    private confirmAndTakeOffline(id: number): Observable<RealtimeChannel> {
        return this.confirmationDialog
            .confirm({
                title: 'Take this channel offline?',
                // A fixed text: the dialog renders it as HTML, so no channel name is put into it.
                message: 'Calls to it will be refused until you turn it back on.',
                confirmText: 'Take offline',
                type: 'warning',
            })
            .pipe(
                filter((result) => result === true),
                switchMap(() => this.setEnabled(id, false))
            );
    }

    private setEnabled(id: number, isEnabled: boolean): Observable<RealtimeChannel> {
        return this.channelService.updateChannel({ id, is_enabled: isEnabled });
    }

    /** Said in a toast, as the other card actions say theirs; a toast shows its message as text. */
    private onSwitched(updated: RealtimeChannel): void {
        const state = updated.is_enabled ? 'online' : 'offline';
        this.toastService.success(`${updated.name} is ${state}.`);
        this.switched.emit(updated);
    }

    /**
     * The switch stays focusable while busy, so the focus normally stays on it; where it fell to the page meanwhile (a
     * press that did not focus it, so the confirmation had nothing to give it back to), it is put back on the switch.
     * A focus the user moved elsewhere is left there.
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

    /** An answer about a channel no longer shown (the host reused this switch for another) is not put under that one. */
    private showErrorFor(channelId: number, message: string | null): void {
        if (this.channel().id === channelId) this.errorState.set(message);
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
