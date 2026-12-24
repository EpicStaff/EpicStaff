import { DOCUMENT } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    afterNextRender,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    inject,
    Injector,
    input,
    output,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import {
    ButtonComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    CustomInputComponent,
    HintMessageComponent,
} from '@shared/components';
import { ApiErrorDetail } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { extractApiErrors, extractHttpErrorMessage, isFocusWithinOrLost } from '@shared/utils';
import { catchError, map, Observable, of, switchMap, tap } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { ChatBinding } from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';

// The desk's delivery error while Telegram refuses the stored token (it was revoked, or the bot deleted).
const TOKEN_REJECTED_DELIVERY_ERROR = 'telegram_token_rejected';

const TOKEN_REJECTED_MESSAGE = 'Telegram did not accept this bot token.';
const TOKEN_MALFORMED_MESSAGE = 'This is not a bot token from @BotFather.';
// The dialog's mode switch removes a bot key before Telegram shows, so only the server's refusal still says this.
const BOT_API_ENABLED_MESSAGE = 'Turn off the bot API to connect Telegram: a desk uses one of them.';

// Another connect or disconnect of this desk is still talking to Telegram: the server refuses this one at once.
const CHANGE_IN_PROGRESS_CODE = 'telegram_change_in_progress';
const CHANGE_IN_PROGRESS_MESSAGE = 'A Telegram change of this desk is in progress. Try again in a moment.';

const DISCONNECT_CONFIRMATION: ConfirmationDialogData = {
    title: 'Disconnect Telegram?',
    message: 'The bot stops answering on this desk.',
    confirmText: 'Disconnect',
    cancelText: 'Cancel',
    type: 'danger',
};

/** What the tab says above the field, by the server's code. */
const CONNECT_REFUSALS: Readonly<Partial<Record<string, string>>> = {
    telegram_needs_https:
        'Telegram needs this service on a public HTTPS address. Ask your administrator to set ' +
        'CHAT_PUBLIC_BASE_URL to an https:// address.',
    telegram_bot_in_use: 'This bot is already connected to another desk.',
    bot_api_enabled: BOT_API_ENABLED_MESSAGE,
    telegram_unavailable: 'Telegram could not be reached. Try again.',
    [CHANGE_IN_PROGRESS_CODE]: CHANGE_IN_PROGRESS_MESSAGE,
};

/** The conflict callout's words, for the live region. */
function conflictAnnouncement(currentUrl: string): string {
    return (
        `This bot already sends its updates to another address: ${currentUrl}. ` +
        "Replacing it stops that address from receiving this bot's messages."
    );
}

let nextConnectionId = 0;

/** The ids of the token field's hint and refusal, unique to one tab. */
function tokenFieldIds(connectionId: number): { hint: string; error: string } {
    return {
        hint: `telegram-connection-${connectionId}-token-hint`,
        error: `telegram-connection-${connectionId}-token-error`,
    };
}

/**
 * A desk's built-in Telegram bot: connects one with a @BotFather token, or shows the connected bot, takes a new token for
 * it (Change token: the connect again, in place, so a revoked token is replaced without a Disconnect) and disconnects
 * it. A bot whose updates already go to another address is taken over only when the user asks (Replace). Read-only
 * without chats:update. Emits the desk as it is after each change.
 */
@Component({
    selector: 'app-chat-telegram-connection',
    imports: [ReactiveFormsModule, ButtonComponent, CustomInputComponent, HintMessageComponent, UserDatePipe],
    templateUrl: './chat-telegram-connection.component.html',
    styleUrls: ['./chat-telegram-connection.component.scss'],
})
export class ChatTelegramConnectionComponent {
    readonly binding = input.required<ChatBinding>();
    readonly canUpdate = input(false);
    /** While the dialog around the tab saves the desk: nothing here may change it meanwhile. */
    readonly disabled = input(false);
    readonly bindingChange = output<ChatBinding>();

    private readonly tokenInput = viewChild<CustomInputComponent>('tokenInput');
    private readonly connectButton = viewChild<ButtonComponent>('connectButton');
    private readonly replaceButton = viewChild<ButtonComponent>('replaceButton');
    private readonly disconnectButton = viewChild<ButtonComponent>('disconnectButton');
    private readonly changeTokenButton = viewChild<ButtonComponent>('changeTokenButton');

    /** While a connect or disconnect is under way: its buttons wait, and so does the dialog's mode switch. */
    private readonly busy = signal(false);
    readonly isBusy = this.busy.asReadonly();
    /** The tab's own request, or the dialog's save, is under way: the actions that change the desk wait. */
    protected readonly isLocked = computed(() => this.isBusy() || this.disabled());
    /** The server's refusal of the typed token, said under the field until it is edited. */
    protected readonly tokenError = signal<string | null>(null);
    /** Any other refusal of a connect, said above the field until the token is edited. */
    protected readonly connectError = signal<string | null>(null);
    /** A refusal of the disconnect the tab has its own words for, said above the button until the next one. */
    protected readonly disconnectError = signal<string | null>(null);
    /** Where the bot sends its updates now, while the user decides whether to replace it; null when no conflict. */
    protected readonly conflictUrl = signal<string | null>(null);
    /** What a screen reader says of the last refusal or conflict, from a live region that is always there. */
    protected readonly announcement = signal('');
    /**
     * While the user types a new token for the connected bot. Sent as a connect: the server keeps the replies waiting to
     * be sent when the token is the same bot's, and drops them for another bot.
     */
    protected readonly isChangingToken = signal(false);
    protected readonly connection = computed(() => this.binding().telegram);
    protected readonly hasBotKey = computed(() => this.binding().bot_api_enabled);
    protected readonly botLink = computed(() => {
        const connection = this.connection();
        return connection ? `https://t.me/${encodeURIComponent(connection.bot_username)}` : null;
    });
    /** The token field and its actions: to connect a bot, or to change the connected bot's token. */
    protected readonly showsTokenForm = computed(
        () => this.canUpdate() && (this.connection() === null || this.isChangingToken())
    );
    protected readonly isTokenRejected = computed(
        () => this.binding().delivery_last_error === TOKEN_REJECTED_DELIVERY_ERROR
    );
    protected readonly canConnect = computed(
        () => !this.isLocked() && !this.hasBotKey() && this.typedToken().trim() !== ''
    );
    protected readonly connectLabel = computed(() => {
        if (this.isChangingToken()) return this.isBusy() ? 'Saving...' : 'Save token';
        return this.isBusy() ? 'Connecting...' : 'Connect';
    });
    /** The hint, and the refusal of the token while it is shown: both are read with the field. */
    protected readonly tokenDescribedBy = computed(() =>
        this.tokenError() === null ? this.tokenIds.hint : `${this.tokenIds.hint} ${this.tokenIds.error}`
    );

    // The token stays in memory only, for a Replace after a conflict; it is cleared once connected.
    protected readonly tokenControl = new FormControl('', { nonNullable: true });
    protected readonly tokenIds = tokenFieldIds(nextConnectionId++);

    // Declared after the control on purpose: it follows its value.
    private readonly typedToken = toSignal(this.tokenControl.valueChanges, { initialValue: '' });
    private readonly chatApi = inject(ChatApiService);
    private readonly confirmationDialogService = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly document = inject(DOCUMENT);
    private readonly injector = inject(Injector);
    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

    constructor() {
        // A refusal or a conflict is about the token that was sent: editing it takes them away.
        this.tokenControl.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            this.tokenError.set(null);
            this.connectError.set(null);
            this.conflictUrl.set(null);
            this.announcement.set('');
        });
    }

    connect(): void {
        if (!this.canConnect()) return;
        this.send(false);
    }

    /** Takes the bot over from the address it sends its updates to now, with the token already typed. */
    replaceWebhook(): void {
        if (this.isLocked() || this.conflictUrl() === null) return;
        this.send(true);
    }

    cancelReplace(): void {
        this.conflictUrl.set(null);
        this.announcement.set('');
        this.moveFocusAfterChange(() => this.focusTokenField());
    }

    /** Shows the token field for the connected bot, with the focus on it. */
    startTokenChange(): void {
        if (this.isLocked()) return;
        this.isChangingToken.set(true);
        this.moveFocusAfterChange(() => this.focusTokenField());
    }

    /** Leaves the connected bot's token as it is: the typed one and any refusal of it go. */
    cancelTokenChange(): void {
        if (this.isBusy()) return;
        this.isChangingToken.set(false);
        this.tokenControl.reset('');
        this.moveFocusAfterChange(() => this.changeTokenButton()?.focus());
    }

    /** Disconnects the bot after a confirm: it stops answering on this desk. */
    disconnect(): void {
        this.confirmAndDisconnect().subscribe();
    }

    /**
     * Disconnects the bot once the user confirms `confirmation` (the Disconnect button's by default; the dialog's mode
     * switch words its own). Emits true once disconnected, false when cancelled or refused; a refusal is said here, as
     * for the button.
     */
    confirmAndDisconnect(confirmation: ConfirmationDialogData = DISCONNECT_CONFIRMATION): Observable<boolean> {
        return this.confirmationDialogService.confirm(confirmation).pipe(
            switchMap((confirmed) => (confirmed === true && !this.isLocked() ? this.sendDisconnect() : of(false))),
            takeUntilDestroyed(this.destroyRef)
        );
    }

    /**
     * Puts the focus on the token field, e.g. once the dialog switches to Telegram; nothing while connected, unless the
     * token is being changed.
     */
    focusTokenField(): void {
        this.tokenInput()?.inputEl?.nativeElement.focus();
    }

    private sendDisconnect(): Observable<boolean> {
        const binding = this.binding();
        this.busy.set(true);
        this.disconnectError.set(null);
        this.announcement.set('');
        return this.chatApi.disconnectTelegram(binding.id).pipe(
            tap(() => {
                this.busy.set(false);
                this.isChangingToken.set(false);
                this.tokenControl.reset('');
                // The server clears the desk's delivery status with the connection; the answer carries no desk.
                this.bindingChange.emit({
                    ...this.binding(),
                    telegram: null,
                    delivery_failing_since: null,
                    delivery_last_error: '',
                });
                this.toastService.success('Telegram disconnected');
                this.moveFocusAfterChange(() => this.focusTokenField());
            }),
            map(() => true),
            catchError((error: HttpErrorResponse) => {
                this.busy.set(false);
                if (extractApiErrors(error)[0]?.code === CHANGE_IN_PROGRESS_CODE) {
                    this.disconnectError.set(CHANGE_IN_PROGRESS_MESSAGE);
                    this.announcement.set(CHANGE_IN_PROGRESS_MESSAGE);
                } else {
                    this.toastService.error(extractHttpErrorMessage(error));
                }
                this.moveFocusAfterChange(() => this.disconnectButton()?.focus());
                return of(false);
            })
        );
    }

    private send(replaceWebhook: boolean): void {
        const previousConnection = this.connection();
        this.busy.set(true);
        this.connectError.set(null);
        // An old refusal of a disconnect is no longer the news: it must not come back once the desk is connected.
        this.disconnectError.set(null);
        this.announcement.set('');
        this.chatApi
            .connectTelegram(this.binding().id, {
                bot_token: this.tokenControl.value.trim(),
                replace_webhook: replaceWebhook,
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (updated) => {
                    this.busy.set(false);
                    this.conflictUrl.set(null);
                    this.isChangingToken.set(false);
                    this.tokenControl.reset('');
                    this.bindingChange.emit(updated);
                    if (previousConnection !== null) {
                        // A token of another bot switches the desk to it (its waiting replies are dropped): the toast
                        // names the new bot. For the same bot nothing else on screen changes: the toast says so.
                        const botUsername = updated.telegram?.bot_username;
                        this.toastService.success(
                            botUsername !== undefined && botUsername !== previousConnection.bot_username
                                ? `Telegram bot changed to @${botUsername}`
                                : 'Telegram bot token changed'
                        );
                        this.moveFocusAfterChange(() => this.changeTokenButton()?.focus());
                    } else {
                        this.moveFocusAfterChange(() => this.disconnectButton()?.focus());
                    }
                },
                error: (error: HttpErrorResponse) => {
                    this.busy.set(false);
                    this.showRefusal(error);
                },
            });
    }

    /**
     * A conflict asks for Replace; a refusal of the token shows under the field; any other above it. Each is said once
     * for screen readers, and the focus goes where the user acts next. A token refusal is read with the field it focuses
     * (its description), so it is announced only when the user had moved the focus elsewhere.
     */
    private showRefusal(error: HttpErrorResponse): void {
        const refusal: ApiErrorDetail | undefined = extractApiErrors(error)[0];
        const currentUrl = refusal?.context?.['current_url'];
        if (refusal?.code === 'telegram_webhook_conflict' && typeof currentUrl === 'string') {
            this.conflictUrl.set(currentUrl);
            this.announcement.set(conflictAnnouncement(currentUrl));
            this.moveFocusAfterChange(() => this.replaceButton()?.focus());
            return;
        }
        this.conflictUrl.set(null);
        const tokenRefusal = this.tokenRefusalMessage(refusal);
        if (tokenRefusal !== null) {
            this.tokenError.set(tokenRefusal);
            this.moveFocusAfterChange(
                () => this.focusTokenField(),
                () => this.announcement.set(`Bot token: ${tokenRefusal}`)
            );
            return;
        }
        const message = this.connectRefusalMessage(refusal) ?? extractHttpErrorMessage(error);
        this.connectError.set(message);
        this.announcement.set(message);
        this.moveFocusAfterChange(() => this.connectButton()?.focus());
    }

    private tokenRefusalMessage(refusal: ApiErrorDetail | undefined): string | null {
        if (refusal?.code === 'telegram_token_rejected') return TOKEN_REJECTED_MESSAGE;
        if (refusal?.code === 'validation_error' && refusal.attr === 'bot_token') return TOKEN_MALFORMED_MESSAGE;
        return null;
    }

    /** The tab's own words for a known refusal; the desk holding the bot is named when the server says (same org). */
    private connectRefusalMessage(refusal: ApiErrorDetail | undefined): string | undefined {
        if (!refusal) return undefined;
        const deskName = refusal.context?.['desk_name'];
        if (refusal.code === 'telegram_bot_in_use' && typeof deskName === 'string' && deskName.trim() !== '') {
            return `This bot is already connected to the desk "${deskName}".`;
        }
        return CONNECT_REFUSALS[refusal.code];
    }

    /**
     * Once the tab is redrawn after an action, moves the focus to the control that follows it: the button pressed is
     * gone or was disabled meanwhile, so the focus would fall to the page. Left alone when the user moved it elsewhere;
     * then `whenLeftAlone` runs instead.
     */
    private moveFocusAfterChange(focus: () => void, whenLeftAlone?: () => void): void {
        afterNextRender(
            () => {
                if (isFocusWithinOrLost(this.document, this.host.nativeElement)) {
                    focus();
                } else {
                    whenLeftAlone?.();
                }
            },
            { injector: this.injector }
        );
    }
}
