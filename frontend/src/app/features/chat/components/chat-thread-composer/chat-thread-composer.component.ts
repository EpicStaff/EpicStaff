import { DecimalPipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    afterRenderEffect,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    input,
    linkedSignal,
    output,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { rxResource, takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    HintMessageComponent,
    JSON_EDITOR_OPTIONS,
    JsonEditorComponent,
} from '@shared/components';
import { chatSendKeys, extractApiErrors, extractHttpErrorMessage, isChatSendKeydown } from '@shared/utils';

import { PLATFORM_IS_MAC } from '../../../../core/services/platform-is-mac.token';
import { UserPreferencesService } from '../../../../services/auth/user-preferences.service';
import { ToastService } from '../../../../services/notifications';
import {
    ChatConversation,
    ChatOperatorMessage,
    ChatSendState,
    ChatVisitorMessageExtras,
} from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';
import { ChatConversationActionsService } from '../../services/chat-conversation-actions.service';
import { ChatInboxStreamService } from '../../services/chat-inbox-stream.service';
import { isConversationClosed } from '../../utils/conversation-close.util';
import { visitorName } from '../../utils/conversation-row.util';
import { isWaitingForPerson } from '../../utils/conversation-wait.util';

export type ChatComposerRole = 'visitor' | 'operator';

/** The conversation is the one the reply was sent on, which the operator may have left by the time it lands. */
export interface ChatOperatorReplySent {
    conversationId: string;
    message: ChatOperatorMessage;
}

const SEND_STATE_NOTICES: Record<ChatSendState, string | null> = {
    processing: null,
    forwarded_to_operator: 'Forwarded to an operator: no run was started.',
    budget_exhausted: 'Budget exhausted: the desk answered with its fixed message or handed off.',
};

/** The keyboard hint under the field: the keys that are not a plain Enter, and what they do. */
interface ShortcutHint {
    keys: readonly string[];
    action: string;
}

/** What the call to take a conversation says in place of the field, and its icon. */
interface TakeOverNote {
    icon: string;
    text: string;
}

let nextComposerId = 0;

const EXTRA_DATA_ERROR = 'Extra data must be a JSON object, e.g. {"plan": "pro"}.';

/**
 * The widget's `chat_extra_data`: empty is none; anything but a JSON object, or one over the desk's limit when it is
 * known, is refused before it is sent. Measured as the server measures it, compact JSON in UTF-8 bytes, except float
 * formatting (the server still decides).
 */
function parseExtraData(
    text: string,
    maxBytes: number | undefined
): { value: Record<string, unknown> | null; error: string | null } {
    if (!text.trim()) return { value: null, error: null };
    try {
        const parsed: unknown = JSON.parse(text);
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            if (maxBytes !== undefined) {
                const size = new TextEncoder().encode(JSON.stringify(parsed)).length;
                if (size > maxBytes) {
                    return { value: null, error: `Extra data is ${size} bytes; at most ${maxBytes} are accepted.` };
                }
            }
            return { value: parsed as Record<string, unknown>, error: null };
        }
    } catch {
        // Falls through to the same error as a valid non-object.
    }
    return { value: null, error: EXTRA_DATA_ERROR };
}

const ROLES: { id: ChatComposerRole; label: string; icon: string }[] = [
    { id: 'visitor', label: 'Visitor', icon: 'user-outline' },
    { id: 'operator', label: 'Operator', icon: 'headset' },
];

/**
 * The open thread's composer. Operators reply on the operator API once they hold the conversation. A test
 * conversation started on this page can also be written to as its visitor: sent on the public API with the visitor
 * token, exactly as the widget would, and locked while the bot replies. Replies arrive on the inbox stream.
 */
@Component({
    selector: 'app-chat-thread-composer',
    imports: [
        DecimalPipe,
        ReactiveFormsModule,
        MatTooltip,
        AppSvgIconComponent,
        HintMessageComponent,
        JsonEditorComponent,
    ],
    templateUrl: './chat-thread-composer.component.html',
    styleUrls: ['./chat-thread-composer.component.scss'],
})
export class ChatThreadComposerComponent {
    readonly conversation = input.required<ChatConversation>();
    // Issued only when a test conversation is created, so only tests started on this page can be written to as the visitor.
    readonly visitorToken = input<string>();
    // A token being fetched for an older test conversation, or why that failed.
    readonly visitorTokenPending = input(false);
    readonly visitorTokenError = input<string>();
    readonly isClaimedByMe = input(false);
    // A claim or release in flight on the page.
    readonly isActionPending = input(false);
    /** The name visitors see on the user's replies on this conversation's desk; null while not known. */
    readonly visibleName = input<string | null>(null);
    readonly claimRequested = output<void>();
    readonly operatorMessageSent = output<ChatOperatorReplySent>();

    // Unset until the view exists: the first conversation's reset may come before it.
    private readonly messageField = viewChild<ElementRef<HTMLTextAreaElement>>('messageField');

    readonly conversationId = computed(() => this.conversation().id);
    readonly isTest = computed(() => this.conversation().is_test);
    readonly canWriteAsVisitor = computed(() => this.isTest() && !!this.visitorToken());
    readonly visitorUnavailableReason = computed(() =>
        this.visitorTokenPending() ? 'Getting a visitor token…' : this.visitorTokenError()
    );
    // Back to the default whenever another conversation opens; a stream update of the same one keeps the choice.
    // A computed key, so an unchanged key does not reach the linked signal.
    private readonly roleKey = computed(() => `${this.conversationId()}:${this.canWriteAsVisitor()}`);
    readonly role = linkedSignal<string, ChatComposerRole>({
        source: this.roleKey,
        computation: () => (this.canWriteAsVisitor() ? 'visitor' : 'operator'),
    });
    // The conversation a send is in flight on: the lock belongs to it, not to whichever conversation is open.
    private readonly sendingOn = signal<string | null>(null);
    readonly isSending = computed(() => this.sendingOn() === this.conversationId());
    readonly notice = signal<string | null>(null);
    // A run the send just started, until the stream reports this conversation again.
    readonly isAwaitingRun = signal(false);
    readonly isProcessing = computed(() => this.conversation().state === 'processing' || this.isAwaitingRun());
    readonly isVisitor = computed(() => this.role() === 'visitor');
    /**
     * A visitor message can go out now, whichever role the composer is on: the thread's action buttons always send as
     * the visitor.
     */
    readonly canSendAsVisitor = computed(() => this.canWriteAsVisitor() && !this.isSending() && !this.isProcessing());
    // Read once per conversation and visitor token, as the widget reads them on load. A new conversation drops the
    // value and any read in flight, so a switch never applies another desk's limits.
    private readonly deskLimitsResource = rxResource({
        params: () => {
            const token = this.canWriteAsVisitor() ? this.visitorToken() : undefined;
            return token ? { conversationId: this.conversationId(), token } : undefined;
        },
        stream: ({ params }) => this.chatApi.getVisitorConversation(params.conversationId, params.token),
    });
    // What a visitor message is held to here. None until read, when unreadable, and for the operator: the server decides.
    private readonly deskLimits = computed(() =>
        this.isVisitor() && this.deskLimitsResource.hasValue() ? this.deskLimitsResource.value() : null
    );
    // In code points, as the server's len() counts: an emoji is one character, not two UTF-16 units.
    protected readonly messageCounter = computed(() => {
        const limits = this.deskLimits();
        return limits ? { count: [...this.messageText()].length, max: limits.max_message_length } : null;
    });
    protected readonly isMessageTooLong = computed(() => {
        const counter = this.messageCounter();
        return !!counter && counter.count > counter.max;
    });
    // Writing as the operator on a conversation the user does not hold: the field gives way to a call to take it.
    readonly takeOverNote = computed<TakeOverNote | null>(() => {
        if (this.isVisitor() || this.isClaimedByMe()) return null;
        const conversation = this.conversation();
        const name = visitorName(conversation);
        if (isWaitingForPerson(conversation))
            return { icon: 'waiting', text: `${name} is waiting for a person. Take over to reply.` };
        if (conversation.mode === 'bot')
            return { icon: 'bot', text: `${name} is talking to the bot. Take over to reply.` };
        return { icon: 'headset', text: `${name} is with another operator. Take over to reply.` };
    });
    // Said under the operator composer only: as the visitor, the user writes under no name.
    readonly operatorVisibleName = computed(() => (this.isVisitor() ? null : this.visibleName()));
    // As the visitor, the token is checked here too, before a send takes the draft.
    readonly canSend = computed(() =>
        this.isVisitor()
            ? this.canSendAsVisitor()
            : this.isClaimedByMe() && !this.isSending() && !this.isActionPending()
    );
    readonly isExtraDataOpen = signal(false);
    // The extra-data error waits for a blur or a send attempt, so it is not announced on every keystroke.
    readonly isExtraDataTouched = signal(false);
    readonly extraData = computed(() => parseExtraData(this.extraDataText(), this.deskLimits()?.extra_data_max_bytes));
    // The message input stays usable while the JSON is wrong or a field is over its limit; only sending is blocked.
    readonly extraDataError = computed(() => (this.isExtraDataTouched() ? this.extraData().error : null));
    readonly canSubmit = computed(
        () => this.canSend() && !(this.isVisitor() && this.extraData().error) && !this.isMessageTooLong()
    );
    // With Enter sending, the hint names the way to a new line; with Ctrl+Enter sending, the way to send.
    protected readonly shortcutHint = computed<ShortcutHint>(() => {
        const sendKey = this.userPreferences.chatSendKey();
        return sendKey === 'enter'
            ? { keys: ['Shift', 'Enter'], action: 'new line' }
            : { keys: chatSendKeys(sendKey, this.isMac), action: 'send' };
    });

    private readonly syncInput = effect(() => {
        if (this.canSend()) this.message.enable();
        else this.message.disable();
    });
    // Keyed on the id: a stream update of the open conversation must not wipe the draft or the notice.
    private readonly resetOnConversation = effect(() => {
        this.conversationId();
        untracked(() => {
            this.message.reset();
            this.extraDataText.set('');
            this.isExtraDataOpen.set(false);
            this.isExtraDataTouched.set(false);
            this.notice.set(null);
        });
    });
    // Any newer row means the stream spoke; a reconnect may have missed the idle (no replay). Either ends the wait.
    private readonly endWaitOnUpdate = effect(() => {
        this.conversation();
        this.chatInboxStream.readyEpoch();
        untracked(() => this.isAwaitingRun.set(false));
    });

    protected readonly roles = ROLES;
    private readonly composerId = nextComposerId++;
    protected readonly visitorUnavailableId = `chat-composer-visitor-unavailable-${this.composerId}`;
    protected readonly message = new FormControl('', { nonNullable: true, validators: [Validators.required] });
    protected readonly messageTooLongId = `chat-composer-message-too-long-${this.composerId}`;
    protected readonly extraDataId = `chat-composer-extra-data-${this.composerId}`;
    protected readonly extraDataEditorOptions = {
        ...JSON_EDITOR_OPTIONS,
        lineNumbers: 'off' as const,
        ariaLabel: 'Extra data (JSON) sent with every visitor message',
    };
    // What the editor holds; parsed once here into the object to send (the editor itself only checks syntax).
    protected readonly extraDataText = signal('');

    private readonly chatApi = inject(ChatApiService);
    private readonly chatInboxStream = inject(ChatInboxStreamService);
    private readonly conversationActions = inject(ChatConversationActionsService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly userPreferences = inject(UserPreferencesService);
    private readonly isMac = inject(PLATFORM_IS_MAC);
    // The draft as a signal, for the counter; declared after the control it reads.
    private readonly messageText = toSignal(this.message.valueChanges, { initialValue: this.message.value });
    // Driven by the control, not by keystrokes: a paste, a send's reset and a conversation switch re-fit it too.
    private readonly fitOnValue = this.message.valueChanges
        .pipe(takeUntilDestroyed())
        .subscribe(() => this.fitMessageField());

    constructor() {
        // The field comes and goes with the take-over call, so each one that appears is fitted to the draft it shows
        // (kept by the control meanwhile) and watched: wrapping depends on the width too, as a pane narrows, widens or
        // turns visible. The previous field's observer goes with it.
        afterRenderEffect((onCleanup) => {
            const field = this.messageField()?.nativeElement;
            if (!field) return;
            this.fitMessageField();
            let width = field.clientWidth;
            const observer = new ResizeObserver(() => {
                // The field's own height changes are observed as well; only a new width changes the wrapping.
                if (field.clientWidth === width) return;
                width = field.clientWidth;
                this.fitMessageField();
            });
            observer.observe(field);
            onCleanup(() => observer.disconnect());
        });
    }

    focus(): void {
        this.messageField()?.nativeElement.focus();
    }

    // Any other Enter is left to the field, which adds a line.
    onKeydown(event: KeyboardEvent): void {
        if (!isChatSendKeydown(event, this.userPreferences.chatSendKey())) return;
        event.preventDefault();
        this.send();
    }

    send(): void {
        if (this.isVisitor()) this.isExtraDataTouched.set(true);
        if (this.message.invalid || !this.canSubmit()) return;
        if (this.isVisitor()) this.sendAsVisitor(this.takeDraft(), this.visitorExtras(), { restoreDraftOnError: true });
        else this.sendAsOperator();
    }

    /**
     * A bot message's action clicked in the thread: sent as the visitor, as the widget sends it, whichever role the
     * composer is on. The draft is left as it is.
     */
    sendVisitorAction(text: string, action?: Record<string, unknown>): void {
        if (!this.canSendAsVisitor()) return;
        // The extra data goes with it as with a typed message, so a wrong one stops it the same way; said up here, as
        // the field's own error shows only under the visitor composer.
        const extraDataError = this.extraData().error;
        if (extraDataError) {
            this.notice.set(extraDataError);
            return;
        }
        this.sendAsVisitor(text, action ? { ...this.visitorExtras(), action } : this.visitorExtras());
    }

    /** Sends `text` on the public API with the visitor token; a failed send puts `text` back as the draft when asked. */
    private sendAsVisitor(
        text: string,
        extras: ChatVisitorMessageExtras,
        { restoreDraftOnError = false }: { restoreDraftOnError?: boolean } = {}
    ): void {
        const token = this.visitorToken();
        if (!token) return;
        // A response for a conversation the operator has since left must not touch the open one.
        const sentOn = this.conversation();
        this.sendingOn.set(sentOn.id);
        this.notice.set(null);
        this.chatApi
            .sendAsVisitor(sentOn.id, token, text, extras)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (result) => {
                    this.endSend(sentOn.id);
                    if (this.conversationId() !== sentOn.id) return;
                    const streamSpoke = this.conversation() !== sentOn;
                    if (result.state === 'processing' && !streamSpoke) this.isAwaitingRun.set(true);
                    this.notice.set(SEND_STATE_NOTICES[result.state]);
                },
                error: (error: HttpErrorResponse) => {
                    this.endSend(sentOn.id);
                    if (this.conversationId() !== sentOn.id) return;
                    if (restoreDraftOnError) this.restoreDraft(text);
                    // Widget-side errors are shown inline, exactly as a widget would.
                    // The first error says it: a refused field (extra data, action) comes first, ahead of a generic one.
                    const firstError = extractApiErrors(error)[0];
                    this.notice.set(firstError?.detail || extractHttpErrorMessage(error));
                    const streamSpoke = this.conversation() !== sentOn;
                    if (firstError?.code === 'run_in_progress' && !streamSpoke) this.isAwaitingRun.set(true);
                    // Closed meanwhile, and the stream missed it: fetched again, the thread turns read-only.
                    if (isConversationClosed(error)) this.conversationActions.refresh(sentOn.id);
                },
            });
    }

    private sendAsOperator(): void {
        const sentOn = this.conversationId();
        const text = this.takeDraft();
        this.sendingOn.set(sentOn);
        this.chatApi
            .reply(sentOn, text)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (message) => {
                    this.endSend(sentOn);
                    this.operatorMessageSent.emit({ conversationId: sentOn, message });
                },
                error: (error: HttpErrorResponse) => {
                    this.endSend(sentOn);
                    // The draft on screen belongs to another conversation once the operator has switched.
                    if (this.conversationId() === sentOn) this.restoreDraft(text);
                    this.toastService.error(extractHttpErrorMessage(error));
                    // Closed meanwhile, and the stream missed it: fetched again, the thread turns read-only.
                    if (isConversationClosed(error)) this.conversationActions.refresh(sentOn);
                },
            });
    }

    // Sent with every visitor message while set; the server keeps the latest value for later runs.
    private visitorExtras(): ChatVisitorMessageExtras {
        const extraData = this.extraData().value;
        return extraData ? { chat_extra_data: extraData } : {};
    }

    // Cleared as the send starts, not when it answers: the field is locked meanwhile, so it would sit there full.
    private takeDraft(): string {
        const text = this.message.value;
        this.message.reset();
        return text;
    }

    // A failed send gives the text back so it is not lost; never over anything the user has typed since.
    private restoreDraft(text: string): void {
        if (!this.message.value) this.message.setValue(text);
    }

    private endSend(conversationId: string): void {
        if (this.sendingOn() === conversationId) this.sendingOn.set(null);
    }

    // One line when empty, growing with the text up to the CSS max-height, past which it scrolls.
    private fitMessageField(): void {
        const field = this.messageField()?.nativeElement;
        if (!field) return;
        field.style.height = 'auto';
        // scrollHeight leaves out the border, which the border-box height includes.
        field.style.height = `${field.scrollHeight + field.offsetHeight - field.clientHeight}px`;
    }
}
