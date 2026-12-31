import { DOCUMENT } from '@angular/common';
import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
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
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import {
    AppSvgIconComponent,
    ButtonComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    HintMessageComponent,
    SelectComponent,
    TooltipComponent,
} from '@shared/components';
import { ActionCode, ApiErrorDetail, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { SecretsStorageService } from '@shared/services';
import { escapeHtml, extractApiErrors, extractHttpErrorMessage, isFocusWithinOrLost } from '@shared/utils';
import { catchError, defer, EMPTY, filter, finalize, map, Observable, of, startWith, switchMap, tap } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { ChatBinding, ChatTelegramWebhookStatus } from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';

// The desk's delivery error while Telegram refuses the stored token (it was revoked, or the bot deleted).
const TOKEN_REJECTED_DELIVERY_ERROR = 'telegram_token_rejected';

// The API error code of a request Telegram refused the token for: the same string, but not the desk's delivery error.
const TOKEN_REJECTED_CODE = 'telegram_token_rejected';
const TOKEN_REJECTED_MESSAGE = 'Telegram did not accept this bot token.';

// The selected secret was deleted since the list was loaded.
const UNKNOWN_SECRET_CODE = 'unknown_secret';

/** What the tab says under the field when the selected secret is refused, by the server's code. */
const SECRET_REFUSALS: Readonly<Partial<Record<string, string>>> = {
    [TOKEN_REJECTED_CODE]: TOKEN_REJECTED_MESSAGE,
    [UNKNOWN_SECRET_CODE]: 'This secret no longer exists. Choose another one.',
    secret_use_forbidden: 'You need the "Use" permission on Secrets to connect Telegram.',
};
const SECRET_WITHOUT_TOKEN_MESSAGE = 'This secret does not hold a bot token from @BotFather.';

// The dialog's mode switch removes a bot key before Telegram shows, so only the server's refusal still says this.
const BOT_API_ENABLED_MESSAGE = 'Turn off the bot API to connect Telegram: a desk uses one of them.';

// Another connect or disconnect of this desk is still talking to Telegram: the server refuses this one at once.
const CHANGE_IN_PROGRESS_CODE = 'telegram_change_in_progress';
const CHANGE_IN_PROGRESS_MESSAGE = 'A Telegram change of this desk is in progress. Try again in a moment.';

const TELEGRAM_UNAVAILABLE_CODE = 'telegram_unavailable';
const TELEGRAM_UNAVAILABLE_MESSAGE = 'Telegram could not be reached. Try again.';

// The desk was disconnected from Telegram elsewhere (another tab, another user) since this dialog opened.
const NOT_CONNECTED_CODE = 'telegram_not_connected';
const NOT_CONNECTED_MESSAGE = 'This desk is no longer connected to Telegram. Close and reopen its settings.';

const WEBHOOK_CHECKING_MESSAGE = 'Checking with Telegram…';
const WEBHOOK_REGISTERING_MESSAGE = 'Registering this desk…';
const WEBHOOK_POINTS_HERE_MESSAGE = 'Messages come to this desk';
const WEBHOOK_ELSEWHERE_MESSAGE = 'Registered in Telegram:';
const WEBHOOK_MISSING_MESSAGE = 'This bot has no webhook in Telegram';
const WEBHOOK_UNREACHABLE_MESSAGE = "Couldn't reach Telegram. Check again in a moment.";
const WEBHOOK_CHECK_FAILED_MESSAGE = "Couldn't check the webhook. Check again in a moment.";
const NO_MESSAGES_TITLE = 'This desk gets no messages';
// Telegram refused the new address or gave no usable answer (the server does not tell them apart): it was not taken.
const REGISTER_REJECTED_TITLE = "Telegram didn't accept the new address";
const REGISTER_REJECTED_MESSAGE = 'Try again. If it keeps failing, check the bot token.';
// Any other refusal: the desk, the token or the server stood in the way.
const REGISTER_REFUSED_TITLE = "Couldn't register this desk";

/** Where Telegram sends the connected bot's updates, as last read; `none` while no bot is connected. */
type WebhookCheck =
    | { state: 'none' }
    | { state: 'loading' }
    | { state: 'loaded'; status: ChatTelegramWebhookStatus }
    /** 502: the chat service could not read the bot's webhook from Telegram. */
    | { state: 'unreachable' }
    /** Telegram refuses the stored token: it was revoked, or the bot deleted. */
    | { state: 'token-rejected' }
    /** The desk has no Telegram connection on the server any more. */
    | { state: 'not-connected' }
    /** Any other failure (permissions, server error, network). */
    | { state: 'error' };

/** A refusal of the last Register: a short title, and what to do about it. */
interface RegisterRefusal {
    title: string;
    message: string;
}

/** A webhook address split for display: the origin (muted) above the path (the part that names the receiver). */
interface WebhookAddress {
    origin: string;
    path: string;
}

/** An address that does not parse is shown whole, as the path. */
function splitWebhookAddress(url: string): WebhookAddress {
    try {
        const parsed = new URL(url);
        return { origin: parsed.origin, path: `${parsed.pathname}${parsed.search}${parsed.hash}` };
    } catch {
        return { origin: '', path: url };
    }
}

/** A check of the webhook asked for; a new object each time, so asking again re-reads it. */
interface WebhookCheckRequest {
    /**
     * The user asked (Check, or the check after their Register): the live region says it runs and what it found. Only
     * the read this request starts; later re-reads of a new connection are not announced.
     */
    announced: boolean;
}

function failedWebhookCheck(error: HttpErrorResponse): WebhookCheck {
    const code = extractApiErrors(error)[0]?.code;
    if (code === TOKEN_REJECTED_CODE) return { state: 'token-rejected' };
    if (code === NOT_CONNECTED_CODE) return { state: 'not-connected' };
    if (code === TELEGRAM_UNAVAILABLE_CODE || error.status === HttpStatusCode.BadGateway) {
        return { state: 'unreachable' };
    }
    return { state: 'error' };
}

/** Taking the bot from another address stops it there: a flow's Telegram trigger or another service. */
function registerConfirmation(currentUrl: string): ConfirmationDialogData {
    return {
        title: 'Register the webhook?',
        message:
            `Telegram sends this bot's updates to <strong>${escapeHtml(currentUrl)}</strong>. Registering this desk ` +
            "points them here, and that address (a flow's Telegram trigger or another service) stops receiving them.",
        confirmText: 'Register',
        cancelText: 'Cancel',
        type: 'warning',
    };
}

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
    [TELEGRAM_UNAVAILABLE_CODE]: TELEGRAM_UNAVAILABLE_MESSAGE,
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

/** The ids of the registration title and the token field's label, hint and refusal, unique to one tab. */
function connectionElementIds(connectionId: number): {
    registrationTitle: string;
    tokenLabel: string;
    tokenHint: string;
    tokenError: string;
} {
    return {
        registrationTitle: `telegram-connection-${connectionId}-registration-title`,
        tokenLabel: `telegram-connection-${connectionId}-token-label`,
        tokenHint: `telegram-connection-${connectionId}-token-hint`,
        tokenError: `telegram-connection-${connectionId}-token-error`,
    };
}

/**
 * A desk's built-in Telegram bot: connects one with the @BotFather token a secret holds, or shows the connected bot,
 * takes a new token for it (Change token: the connect again, in place, so a revoked token is replaced without a
 * Disconnect) and disconnects it. The desk keeps its own copy of the token, so nothing here shows which secret it came
 * from. A bot whose updates already go to another address is taken over only when the user asks (Replace). Read-only
 * without chats:update. Emits the desk as it is after each change.
 *
 * While connected it reads from Telegram where the bot sends its updates: a flow's Telegram trigger or another service
 * may have taken the bot's webhook since, and then the desk gets nothing. Register points the webhook at this desk
 * again, with the stored token.
 */
@Component({
    selector: 'app-chat-telegram-connection',
    imports: [
        ReactiveFormsModule,
        AppSvgIconComponent,
        ButtonComponent,
        HintMessageComponent,
        SelectComponent,
        TooltipComponent,
        UserDatePipe,
    ],
    templateUrl: './chat-telegram-connection.component.html',
    styleUrls: ['./chat-telegram-connection.component.scss'],
})
export class ChatTelegramConnectionComponent {
    readonly binding = input.required<ChatBinding>();
    readonly canUpdate = input(false);
    /** While the dialog around the tab saves the desk: nothing here may change it meanwhile. */
    readonly disabled = input(false);
    readonly bindingChange = output<ChatBinding>();

    private readonly secretSelect = viewChild<SelectComponent>('secretSelect');
    private readonly tokenHint = viewChild<ElementRef<HTMLElement>>('tokenHint');
    private readonly connectButton = viewChild<ButtonComponent>('connectButton');
    private readonly replaceButton = viewChild<ButtonComponent>('replaceButton');
    private readonly disconnectButton = viewChild<ButtonComponent>('disconnectButton');
    private readonly changeTokenButton = viewChild<ButtonComponent>('changeTokenButton');
    private readonly cancelTokenChangeButton = viewChild<ButtonComponent>('cancelTokenChangeButton');
    private readonly checkWebhookButton = viewChild<ButtonComponent>('checkWebhookButton');
    private readonly reconnectWebhookButton = viewChild<ButtonComponent>('reconnectWebhookButton');

    /**
     * While a connect, a disconnect or a webhook Register is under way: its buttons wait, and so do the dialog's mode
     * switch, Save and close.
     */
    private readonly busy = signal(false);
    readonly isBusy = this.busy.asReadonly();
    /** The tab's own request, or the dialog's save, is under way: the actions that change the desk wait. */
    protected readonly isLocked = computed(() => this.isBusy() || this.disabled());
    /** The server's refusal of the selected secret or its token, said under the field until one is selected again. */
    protected readonly tokenError = signal<string | null>(null);
    /** Any other refusal of a connect, said above the field until a secret is selected again. */
    protected readonly connectError = signal<string | null>(null);
    /** A refusal of the disconnect the tab has its own words for, said above the button until the next one. */
    protected readonly disconnectError = signal<string | null>(null);
    /** Where the bot sends its updates now, while the user decides whether to replace it; null when no conflict. */
    protected readonly conflictUrl = signal<string | null>(null);
    /** What a screen reader says of the last refusal or conflict, from a live region that is always there. */
    protected readonly announcement = signal('');
    /**
     * While the user selects a new token for the connected bot. Sent as a connect: the server keeps the replies waiting to
     * be sent when the token is the same bot's, and drops them for another bot.
     */
    protected readonly isChangingToken = signal(false);
    protected readonly connection = computed(() => this.binding().telegram);
    protected readonly hasBotKey = computed(() => this.binding().bot_api_enabled);
    protected readonly botLink = computed(() => {
        const connection = this.connection();
        return connection ? `https://t.me/${encodeURIComponent(connection.bot_username)}` : null;
    });
    /**
     * Where Telegram sends the connected bot's updates: read when a connection shows or changes, and on Check. Before
     * the first read of a connection is under way, it is shown as loading.
     */
    protected readonly webhookCheck = computed<WebhookCheck>(() => {
        const check = this.fetchedWebhookCheck();
        return check.state === 'none' && this.connection() !== null ? { state: 'loading' } : check;
    });
    protected readonly webhookStatus = computed(() => {
        const check = this.webhookCheck();
        return check.state === 'loaded' ? check.status : null;
    });
    protected readonly isCheckingWebhook = computed(() => this.webhookCheck().state === 'loading');
    /** While the Register this tab sent is under way: the status line says so, and its button waits. */
    protected readonly isRegisteringWebhook = signal(false);
    /** The bot's updates go to another address or nowhere: Register points them at this desk again. */
    protected readonly showsReconnect = computed(() => {
        const status = this.webhookStatus();
        return this.canUpdate() && status !== null && !status.points_here;
    });
    /** The card's status line: what the check found, or why it found nothing; null while no bot is connected. */
    protected readonly webhookStatusLine = computed(() =>
        this.isRegisteringWebhook() ? WEBHOOK_REGISTERING_MESSAGE : this.webhookLine(this.webhookCheck())
    );
    /** A spinner leads the status line while Telegram is asked something. */
    protected readonly isWaitingForTelegram = computed(() => this.isCheckingWebhook() || this.isRegisteringWebhook());
    /** The check failed: its line is a warning. */
    protected readonly isWebhookCheckFailed = computed(() => {
        const state = this.webhookCheck().state;
        return state !== 'none' && state !== 'loading' && state !== 'loaded';
    });
    /** The address Telegram sends the updates to, split for display; null while there is none to show. */
    protected readonly webhookAddress = computed(() => {
        const url = this.webhookStatus()?.url;
        return url ? splitWebhookAddress(url) : null;
    });
    /** Why the desk gets nothing, under the warning's title; the Register advice only for who may register. */
    protected readonly noMessagesText = computed(() => {
        const status = this.webhookStatus();
        if (status === null || status.points_here) return null;
        if (status.url === '') {
            return this.canUpdate()
                ? 'Telegram has nowhere to send them. Register to bring them here.'
                : 'Telegram has nowhere to send them.';
        }
        return this.canUpdate()
            ? 'Telegram sends them only to the address above. Register to bring them here; that address will stop ' +
                  'getting them.'
            : 'Telegram sends them only to the address above.';
    });
    /** A refusal of the last Register, said in place of the warning until the next check. */
    protected readonly registerRefusal = signal<RegisterRefusal | null>(null);
    protected readonly registerLabel = computed(() => {
        if (this.isRegisteringWebhook()) return 'Registering…';
        return this.registerRefusal() === null ? 'Register' : 'Try again';
    });
    private readonly fetchedWebhookCheck = signal<WebhookCheck>({ state: 'none' });
    private readonly webhookCheckRequest = signal<WebhookCheckRequest>({ announced: false });
    /** The connection a check is about: a new one (connected, another bot, connected again) is checked again. */
    private readonly checkedConnection = computed(() => {
        const { id, telegram } = this.binding();
        return telegram === null ? null : `${id} ${telegram.bot_username} ${telegram.connected_at}`;
    });
    /** Changes once per check to run: several reasons at once (a Register's desk and its re-check) run one. */
    private readonly webhookCheckTrigger = computed(
        () => ({ connection: this.checkedConnection(), request: this.webhookCheckRequest() }),
        { equal: (previous, next) => previous.connection === next.connection && previous.request === next.request }
    );
    /** The token field and its actions: to connect a bot, or to change the connected bot's token. */
    protected readonly showsTokenForm = computed(
        () => this.canUpdate() && (this.connection() === null || this.isChangingToken())
    );
    protected readonly isTokenRejected = computed(
        () => this.binding().delivery_last_error === TOKEN_REJECTED_DELIVERY_ERROR
    );
    /** The list of secrets needs Read, and the server takes a secret's value only from a user with Use. */
    protected readonly canSelectSecret = computed(
        () =>
            this.permissionsService.can(ResourceCode.Secrets, ActionCode.Read) &&
            this.permissionsService.can(ResourceCode.Secrets, ActionCode.Use)
    );
    /** Live secrets only: the desk keeps no link to a secret, so one deleted while selected is not offered again. */
    protected readonly secretItems = computed(() => this.secretsStorageService.selectItems(null));
    /** While the secrets are first loaded: an empty list does not mean the organization has none. */
    protected readonly isLoadingSecrets = signal(false);
    /** The selected secret still exists: one deleted meanwhile is gone from the live secrets, or in the recycle bin. */
    private readonly isLiveSecretSelected = computed(() => {
        const secretId = this.selectedSecretId();
        return this.secretsStorageService.secrets().some((secret) => secret.id === secretId);
    });
    protected readonly canConnect = computed(
        () => !this.isLocked() && !this.hasBotKey() && this.canSelectSecret() && this.isLiveSecretSelected()
    );
    protected readonly connectLabel = computed(() => {
        if (this.isChangingToken()) return this.isBusy() ? 'Saving...' : 'Save token';
        return this.isBusy() ? 'Connecting...' : 'Connect';
    });
    /** The hint, and the refusal of the token while it is shown: both are read with the field. */
    protected readonly tokenDescribedBy = computed(() =>
        this.tokenError() === null
            ? this.elementIds.tokenHint
            : `${this.elementIds.tokenHint} ${this.elementIds.tokenError}`
    );

    // Stays selected for a Replace after a conflict; emptied once connected, as the desk has no link to the secret.
    protected readonly secretControl = new FormControl<number | null>(null);
    protected readonly elementIds = connectionElementIds(nextConnectionId++);
    protected readonly noMessagesTitle = NO_MESSAGES_TITLE;

    // Declared after the control on purpose: it follows its value.
    private readonly selectedSecretId = toSignal(this.secretControl.valueChanges, { initialValue: null });
    private readonly chatApi = inject(ChatApiService);
    private readonly secretsStorageService = inject(SecretsStorageService);
    private readonly permissionsService = inject(PermissionsService);
    private readonly confirmationDialogService = inject(ConfirmationDialogService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly document = inject(DOCUMENT);
    private readonly injector = inject(Injector);
    private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

    constructor() {
        // A refusal or a conflict is about the secret that was sent: selecting one again takes them away.
        this.secretControl.valueChanges.pipe(takeUntilDestroyed(this.destroyRef)).subscribe(() => {
            this.tokenError.set(null);
            this.connectError.set(null);
            this.conflictUrl.set(null);
            this.announcement.set('');
        });

        // The secrets are loaded only for a user who gets to select one. After a failed load the list stays empty; the
        // next time the field shows, it is loaded again.
        toObservable(computed(() => this.showsTokenForm() && this.canSelectSecret()))
            .pipe(
                filter((offersSecrets) => offersSecrets),
                switchMap(() => this.loadSecrets()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();

        // A newer check replaces one still running; none runs while no bot is connected. Only the check the user just
        // asked for is announced: a later re-read for a new connection keeps the same request, so it stays silent.
        let previousRequest: WebhookCheckRequest | null = null;
        toObservable(this.webhookCheckTrigger)
            .pipe(
                switchMap(({ connection, request }) => {
                    const isNewRequest = request !== previousRequest;
                    previousRequest = request;
                    if (connection === null) return of<WebhookCheck>({ state: 'none' });
                    return this.readWebhook(request.announced && isNewRequest);
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((check) => this.fetchedWebhookCheck.set(check));
    }

    connect(): void {
        if (!this.canConnect()) return;
        this.send(false);
    }

    /** Takes the bot over from the address it sends its updates to now, with the secret already selected. */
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

    /** Leaves the connected bot's token as it is: the selected secret and any refusal of it go. */
    cancelTokenChange(): void {
        if (this.isBusy()) return;
        this.isChangingToken.set(false);
        this.secretControl.reset();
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

    /** Reads again where Telegram sends the bot's updates. */
    checkWebhook(): void {
        if (this.isBusy() || this.isCheckingWebhook() || this.connection() === null) return;
        this.webhookCheckRequest.set({ announced: true });
    }

    /**
     * Points the bot's updates at this desk again, with the stored token. When they go to another address, only after a
     * confirm: that address stops receiving them. Nothing is taken from anyone when the bot has no webhook.
     */
    reconnectWebhook(): void {
        const status = this.webhookStatus();
        if (this.isLocked() || !this.canUpdate() || status === null || status.points_here) return;
        const confirmed$ =
            status.url === '' ? of(true) : this.confirmationDialogService.confirm(registerConfirmation(status.url));
        confirmed$
            .pipe(
                switchMap((confirmed) => (confirmed === true && !this.isLocked() ? this.sendReconnect() : of(false))),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe();
    }

    /**
     * Puts the focus on the token field, e.g. once the dialog switches to Telegram; nothing while connected, unless the
     * token is being changed. A user who may not select a secret has the field disabled: the focus goes to Cancel, or
     * without one to the hint, which says why.
     */
    focusTokenField(): void {
        if (this.canSelectSecret()) {
            this.secretSelect()?.focus();
            return;
        }
        const cancelButton = this.cancelTokenChangeButton();
        if (cancelButton) cancelButton.focus();
        else this.tokenHint()?.nativeElement.focus();
    }

    private loadSecrets(): Observable<unknown> {
        return defer(() => {
            this.isLoadingSecrets.set(true);
            return this.secretsStorageService.getSecrets();
        }).pipe(
            catchError(() => {
                this.toastService.error('Failed to load secrets.');
                return EMPTY;
            }),
            finalize(() => this.isLoadingSecrets.set(false))
        );
    }

    private sendReconnect(): Observable<boolean> {
        this.busy.set(true);
        this.isRegisteringWebhook.set(true);
        this.registerRefusal.set(null);
        this.announcement.set('');
        return this.chatApi.reconnectTelegramWebhook(this.binding().id).pipe(
            tap((updated) => {
                this.busy.set(false);
                this.isRegisteringWebhook.set(false);
                this.bindingChange.emit(updated);
                this.toastService.success('Telegram webhook registered');
                // Read back what Telegram now has, and say it: the Register button goes once it points here.
                this.webhookCheckRequest.set({ announced: true });
                this.moveFocusAfterChange(() => this.checkWebhookButton()?.focus());
            }),
            map(() => true),
            catchError((error: HttpErrorResponse) => {
                this.busy.set(false);
                this.isRegisteringWebhook.set(false);
                const refusal = this.registerRefusalOf(error);
                this.registerRefusal.set(refusal);
                this.announcement.set(`${refusal.title}. ${refusal.message}`);
                this.moveFocusAfterChange(() => this.reconnectWebhookButton()?.focus());
                return of(false);
            })
        );
    }

    private registerRefusalOf(error: HttpErrorResponse): RegisterRefusal {
        switch (extractApiErrors(error)[0]?.code) {
            case CHANGE_IN_PROGRESS_CODE:
                return { title: REGISTER_REFUSED_TITLE, message: CHANGE_IN_PROGRESS_MESSAGE };
            case TELEGRAM_UNAVAILABLE_CODE:
                return { title: REGISTER_REJECTED_TITLE, message: REGISTER_REJECTED_MESSAGE };
            case NOT_CONNECTED_CODE:
                return { title: REGISTER_REFUSED_TITLE, message: NOT_CONNECTED_MESSAGE };
            case TOKEN_REJECTED_CODE:
                return { title: REGISTER_REFUSED_TITLE, message: this.tokenRejectedAdvice() };
            default:
                return { title: REGISTER_REFUSED_TITLE, message: extractHttpErrorMessage(error) };
        }
    }

    /** Reads the webhook; a check the user asked for is said in the live region as it starts and when it ends. */
    private readWebhook(announced: boolean): Observable<WebhookCheck> {
        return defer(() => {
            // A refusal of an earlier Register is no longer the news once the webhook is read again.
            this.registerRefusal.set(null);
            if (announced) this.announcement.set(WEBHOOK_CHECKING_MESSAGE);
            return this.chatApi.getTelegramWebhook(this.binding().id);
        }).pipe(
            map((status): WebhookCheck => ({ state: 'loaded', status })),
            catchError((error: HttpErrorResponse) => of(failedWebhookCheck(error))),
            tap((check) => {
                if (announced) this.announcement.set(this.webhookSummary(check));
            }),
            startWith<WebhookCheck>({ state: 'loading' })
        );
    }

    private webhookLine(check: WebhookCheck): string | null {
        switch (check.state) {
            case 'none':
                return null;
            case 'loading':
                return WEBHOOK_CHECKING_MESSAGE;
            case 'loaded':
                if (check.status.points_here) return WEBHOOK_POINTS_HERE_MESSAGE;
                return check.status.url === '' ? WEBHOOK_MISSING_MESSAGE : WEBHOOK_ELSEWHERE_MESSAGE;
            case 'unreachable':
                return WEBHOOK_UNREACHABLE_MESSAGE;
            case 'token-rejected':
                // The delivery callout above already says how to fix it.
                return this.isTokenRejected() ? TOKEN_REJECTED_MESSAGE : this.tokenRejectedAdvice();
            case 'not-connected':
                return NOT_CONNECTED_MESSAGE;
            case 'error':
                return WEBHOOK_CHECK_FAILED_MESSAGE;
        }
    }

    /** What the live region says of a finished check: the status line, with the address and the warning it shows. */
    private webhookSummary(check: WebhookCheck): string {
        if (check.state !== 'loaded') return this.webhookLine(check) ?? '';
        const { url, points_here, last_error_message } = check.status;
        if (!points_here) {
            const found = url === '' ? `${WEBHOOK_MISSING_MESSAGE}.` : `${WEBHOOK_ELSEWHERE_MESSAGE} ${url}.`;
            return `${found} ${NO_MESSAGES_TITLE}.`;
        }
        return last_error_message
            ? `${WEBHOOK_POINTS_HERE_MESSAGE}. Its last delivery failed: ${last_error_message}`
            : `${WEBHOOK_POINTS_HERE_MESSAGE}.`;
    }

    private tokenRejectedAdvice(): string {
        return this.canUpdate()
            ? `${TOKEN_REJECTED_MESSAGE} Change the token to a new one from @BotFather.`
            : TOKEN_REJECTED_MESSAGE;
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
                this.secretControl.reset();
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
        const secretId = this.secretControl.value;
        if (secretId === null) return;
        const previousConnection = this.connection();
        this.busy.set(true);
        this.connectError.set(null);
        // An old refusal of a disconnect is no longer the news: it must not come back once the desk is connected.
        this.disconnectError.set(null);
        this.announcement.set('');
        this.chatApi
            .connectTelegram(this.binding().id, {
                secret_id: secretId,
                replace_webhook: replaceWebhook,
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (updated) => {
                    this.busy.set(false);
                    this.conflictUrl.set(null);
                    this.isChangingToken.set(false);
                    this.secretControl.reset();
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
     * A conflict asks for Replace; a refusal of the secret or its token shows under the field; any other above it. Each
     * is said once for screen readers, and the focus goes where the user acts next. A refusal under the field is read
     * with the field it focuses (its description), so it is announced only when the user had moved the focus elsewhere.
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
            // Takes the deleted secret off the list. The selection stays as it is, so the refusal stays shown too.
            if (refusal?.code === UNKNOWN_SECRET_CODE) this.secretsStorageService.reloadIfLoaded();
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
        if (!refusal) return null;
        if (refusal.code === 'validation_error' && refusal.attr === 'secret_id') return SECRET_WITHOUT_TOKEN_MESSAGE;
        return SECRET_REFUSALS[refusal.code] ?? null;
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
