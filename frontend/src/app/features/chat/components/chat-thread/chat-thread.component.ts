import { DOCUMENT, NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    afterNextRender,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    LOCALE_ID,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import { AppSvgIconComponent, ButtonComponent, JsonEditorComponent, SpinnerComponent } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { extractHttpErrorMessage, tickingNow } from '@shared/utils';
import { filter, Subscription } from 'rxjs';

import { PhoneLayoutService } from '../../../../core/services/phone-layout.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { UserPreferencesService } from '../../../../services/auth/user-preferences.service';
import { ToastService } from '../../../../services/notifications';
import { ChatTextClampDirective } from '../../directives/chat-text-clamp.directive';
import { ChatConversation, ChatOperatorMessage } from '../../models/chat.model';
import { ChatMarkdownPipe } from '../../pipes/chat-markdown.pipe';
import { CHAT_MESSAGES_PAGE_SIZE, ChatApiService } from '../../services/chat-api.service';
import { ChatConversationActionsService } from '../../services/chat-conversation-actions.service';
import { ChatDesksStorageService } from '../../services/chat-desks-storage.service';
import { ChatInboxStreamService } from '../../services/chat-inbox-stream.service';
import { ChatMyAliasesStorageService } from '../../services/chat-my-aliases-storage.service';
import { ChatVisitorTokensStore } from '../../services/chat-visitor-tokens.store';
import { isDeskBuilder } from '../../utils/chat-permissions.util';
import { closedSummary, isClosed } from '../../utils/conversation-close.util';
import { conversationTimeLabel, messageTime, operatorName } from '../../utils/conversation-row.util';
import { microseconds, upsertMessage } from '../../utils/inbox-merge.util';
import {
    actionJsonHint,
    latestBotReplyId,
    MessageActionControl,
    MessageActionGroup,
    messageActionGroups,
} from '../../utils/message-actions.util';
import {
    ChatOperatorReplySent,
    ChatThreadComposerComponent,
} from '../chat-thread-composer/chat-thread-composer.component';
import { ChatThreadHeaderComponent } from '../chat-thread-header/chat-thread-header.component';

// The closed banner's time changes form at midnight only ("14:05", then "Oct 5, 14:05"): a minute is close enough.
const CLOCK_TICK_MS = 60_000;
// A pasted text can run to thousands of lines: a visitor message longer than this shows its first lines only.
const VISITOR_MESSAGE_LINES = 10;

let nextThreadId = 0;

/** Something that happened to the conversation, shown as a line in the thread: queued (orange) or joined (green). */
interface ThreadEvent {
    kind: 'queued' | 'joined';
    at: string;
    text: string;
}

/** A thread event and the message it goes before; null after the last one. */
interface PlacedThreadEvent extends ThreadEvent {
    beforeMessageId: string | null;
}

/**
 * The open conversation: its header, its messages (newest first in view, older ones paged in as the user scrolls up)
 * and its composer. A closed conversation is read-only: a banner says why it closed where the composer was. Needs the
 * chat page's `OpenConversationService` and `ChatVisitorTokensStore`.
 */
@Component({
    selector: 'app-chat-thread',
    imports: [
        UserDatePipe,
        NgTemplateOutlet,
        RouterLink,
        AppSvgIconComponent,
        ButtonComponent,
        ChatMarkdownPipe,
        ChatTextClampDirective,
        ChatThreadComposerComponent,
        ChatThreadHeaderComponent,
        JsonEditorComponent,
        MatTooltip,
        SpinnerComponent,
    ],
    templateUrl: './chat-thread.component.html',
    styleUrl: './chat-thread.component.scss',
    host: {
        '[class.chat-thread--phone]': 'isPhone()',
    },
})
export class ChatThreadComponent {
    readonly conversation = input.required<ChatConversation>();
    /** The list the phone's Back returns to: the desk name or All desks; empty while not known. */
    readonly listTitle = input('');
    readonly isAllBindings = input(false);

    private readonly header = viewChild(ChatThreadHeaderComponent);
    private readonly composer = viewChild(ChatThreadComposerComponent);
    private readonly threadScroller = viewChild<ElementRef<HTMLElement>>('threadScroller');
    private readonly olderSentinel = viewChild<ElementRef<HTMLElement>>('olderSentinel');
    private readonly closedBannerElement = viewChild<ElementRef<HTMLElement>>('closedBannerElement');

    readonly messages = signal<ChatOperatorMessage[]>([]);
    readonly hasOlderMessages = signal(false);
    /** Messages whose raw data is open. */
    protected readonly openRawIds = signal<ReadonlySet<string>>(new Set());
    /** Long visitor messages shown in full. */
    protected readonly expandedMessageIds = signal<ReadonlySet<string>>(new Set());
    readonly isLoadingOlder = signal(false);
    // The composer knows of a run its send just started before the stream does; none while closed (no composer).
    protected readonly isBotReplying = computed(() => this.composer()?.isProcessing() ?? false);

    private readonly conversationId = computed(() => this.conversation().id);
    /** The conversation's desk; null while that desk is not known. */
    readonly binding = computed(
        () => this.desksStorage.desks().find((binding) => binding.id === this.conversation().binding_id) ?? null
    );
    readonly canUse = computed(() => this.permissionsService.can(ResourceCode.Chats, ActionCode.Use));
    private readonly canBuildDesks = computed(() => isDeskBuilder(this.permissionsService));
    private readonly canReadFlows = computed(() => this.permissionsService.can(ResourceCode.Flows, ActionCode.Read));
    /** Closed: read-only, with no actions, and a banner where the composer was. */
    readonly isClosed = computed(() => isClosed(this.conversation()));
    // The current time, for the banner's: it shows a date once the close is no longer today.
    private readonly now = tickingNow(CLOCK_TICK_MS);
    /** Why and when the conversation closed: "Closed · Resolved by Mike · 14:05"; empty while it is open. */
    readonly closedBanner = computed(() => {
        const conversation = this.conversation();
        if (!isClosed(conversation)) return '';
        const myUserId = this.profileService.currentUserSignal()?.id ?? null;
        return closedSummary(
            conversation,
            this.binding()?.style ?? null,
            myUserId,
            this.now(),
            this.locale,
            this.displayZone()
        );
    });
    /**
     * What happened to the conversation, as lines in the thread where it happened: the hand-off to the queue, then the
     * operator joining. Drawn from the conversation, which keeps only the latest of each: no hand-off line for a
     * take-over straight from the bot (no reason), none of either once back with the bot.
     */
    private readonly threadEvents = computed<ThreadEvent[]>(() => {
        const conversation = this.conversation();
        const events: ThreadEvent[] = [];
        if (conversation.handoff_at && conversation.handoff_reason) {
            events.push({
                kind: 'queued',
                at: conversation.handoff_at,
                text: `Moved to the queue: ${conversation.handoff_reason}`,
            });
        }
        const holderId = conversation.assigned_operator_id;
        if (conversation.claimed_at && holderId !== null) {
            const isMe = holderId === this.profileService.currentUserSignal()?.id;
            const who = isMe ? 'You have' : `${operatorName(holderId, conversation.assigned_operator_name)}`;
            events.push({ kind: 'joined', at: conversation.claimed_at, text: `${who} joined the conversation` });
        }
        return events.sort((left, right) => microseconds(left.at) - microseconds(right.at));
    });
    /**
     * Each event placed before the first message after it, or last (`beforeMessageId` null). One that falls before the
     * loaded messages is left out while older pages are not loaded: its place is not known yet.
     */
    protected readonly threadNotes = computed<PlacedThreadEvent[]>(() => {
        const messages = this.messages();
        return this.threadEvents().flatMap((event) => {
            const eventTime = microseconds(event.at);
            const nextIndex = messages.findIndex((message) => microseconds(message.created_at) > eventTime);
            if (nextIndex === 0 && this.hasOlderMessages()) return [];
            return [{ ...event, beforeMessageId: nextIndex === -1 ? null : messages[nextIndex].id }];
        });
    });
    /** The name visitors see on the user's replies on the conversation's desk; null until that desk is known. */
    readonly myNameOnConversationDesk = computed(() => {
        const binding = this.binding();
        return binding ? this.myAliasesStorage.visibleNameOn(binding) : null;
    });
    /** The user holds the conversation, which is still open: a closed one is nobody's to work on. */
    readonly isClaimedByMe = computed(() => {
        const conversation = this.conversation();
        const me = this.profileService.currentUserSignal();
        return (
            conversation.mode === 'human' &&
            !isClosed(conversation) &&
            !!me &&
            conversation.assigned_operator_id === me.id
        );
    });
    /**
     * The bot reply whose actions send now, as the visitor, through the composer: the newest one while nobody has
     * written after it, on a test chat still with the bot, while the composer could send a visitor message; null when
     * none does. No composer (closed, or no Chats Use) means none.
     */
    protected readonly sendableReplyId = computed(() => {
        const canSend = this.conversation().mode === 'bot' && (this.composer()?.canSendAsVisitor() ?? false);
        return canSend ? latestBotReplyId(this.messages()) : null;
    });
    /** Action links open on an open test chat only: a live chat's buttons are the visitor's, not the user's. */
    protected readonly canOpenActionLinks = computed(() => this.conversation().is_test && !this.isClosed());
    /**
     * What each bot message's actions become under it, in the widget's groups, by message id; a message with none is
     * left out. Built when the messages change, not on every render.
     */
    protected readonly actionGroupsByMessage = computed(() => {
        const groupsByMessage = new Map<string, MessageActionGroup[]>();
        for (const message of this.messages()) {
            if (message.role !== 'assistant') continue;
            const groups = messageActionGroups(message.actions);
            if (groups.length) groupsByMessage.set(message.id, groups);
        }
        return groupsByMessage;
    });
    // A boolean of its own, so a conversation update that keeps it does not rebuild the hints below.
    private readonly isTest = computed(() => this.conversation().is_test);
    /** On a test chat, where Raw data shows, each action control's JSON hint, built once per control; none elsewhere. */
    private readonly actionJsonHints = computed(() => {
        const hints = new Map<MessageActionControl, string>();
        if (!this.isTest()) return hints;
        for (const groups of this.actionGroupsByMessage().values()) {
            for (const control of groups.flatMap((group) => group.rows.flat())) {
                hints.set(control, actionJsonHint(control.source));
            }
        }
        return hints;
    });

    /**
     * A close takes away what the user was on (the composer, Resolve, the ⋯ menu): once the conversation turns
     * closed, the focus moves to the banner that says so, unless it is still somewhere on the page.
     */
    private readonly focusBannerOnClose = effect(() => {
        const id = this.conversationId();
        const closed = this.isClosed();
        untracked(() => {
            const turnedClosed = closed && this.openState?.id === id && !this.openState.closed;
            this.openState = { id, closed };
            if (!turnedClosed) return;
            afterNextRender(
                () => {
                    const active = this.document.activeElement;
                    if (!active || active === this.document.body || !active.isConnected) {
                        this.closedBannerElement()?.nativeElement.focus();
                    }
                },
                { injector: this.injector }
            );
        });
    });
    /**
     * Infinite scroll up: the sentinel row entering the thread viewport loads the next older page. Only after the
     * user scrolled this thread, so the first render (anchored at the bottom) does not page by itself. The thread
     * is a column-reverse scroller anchored at its end, so prepended messages leave the view where it was.
     */
    private readonly loadOlderOnSentinel = effect((onCleanup) => {
        const sentinel = this.olderSentinel()?.nativeElement;
        const root = this.threadScroller()?.nativeElement;
        if (!sentinel || !root || typeof IntersectionObserver === 'undefined') return;
        const observer = new IntersectionObserver(
            (entries) => {
                if (this.hasUserScrolled && entries.some((entry) => entry.isIntersecting)) this.loadOlderMessages();
            },
            { root }
        );
        observer.observe(sentinel);
        onCleanup(() => observer.disconnect());
    });
    // A test conversation started elsewhere (or before a reload) has no token here yet: get one to write as its visitor.
    // A closed one takes no more messages.
    private readonly fetchVisitorToken = effect(() => {
        const conversation = this.conversation();
        if (!conversation.is_test || !this.canBuildDesks() || isClosed(conversation)) return;
        untracked(() => this.visitorTokens.ensure(conversation.id));
    });
    private readonly loadThreadOnSelect = effect(() => {
        const id = this.conversationId();
        this.chatInboxStream.readyEpoch();
        untracked(() => this.loadThread(id));
    });
    // Raw data and long messages close on another conversation; not on a reconnect: the same messages stay on screen.
    private readonly closeMessagesOnSelect = effect(() => {
        this.conversationId();
        untracked(() => {
            this.openRawIds.set(new Set());
            this.expandedMessageIds.set(new Set());
        });
    });

    protected readonly visitorMessageLines = VISITOR_MESSAGE_LINES;
    /** The hidden "Opens in a new tab" that describes every action link. */
    protected readonly newTabHintId = `chat-thread-new-tab-hint-${nextThreadId++}`;

    protected readonly isActionPending = inject(ChatConversationActionsService).isPending;
    protected readonly isPhone = inject(PhoneLayoutService).isPhone;
    protected readonly visitorTokens = inject(ChatVisitorTokensStore);

    private readonly chatApi = inject(ChatApiService);
    private readonly chatInboxStream = inject(ChatInboxStreamService);
    private readonly conversationActions = inject(ChatConversationActionsService);
    private readonly desksStorage = inject(ChatDesksStorageService);
    private readonly myAliasesStorage = inject(ChatMyAliasesStorageService);
    private readonly profileService = inject(ProfileService);
    private readonly permissionsService = inject(PermissionsService);
    private readonly toastService = inject(ToastService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly injector = inject(Injector);
    private readonly document = inject(DOCUMENT);
    private readonly locale = inject(LOCALE_ID);
    private readonly displayZone = inject(UserPreferencesService).displayZone;
    private threadId: string | null = null;
    private hasUserScrolled = false;
    // Bumped whenever the shown messages start over; an older page lands only in the thread it was requested for.
    private threadEpoch = 0;
    private olderRequest: Subscription | null = null;
    // The conversation shown last and whether it was closed, to tell a close from opening a closed conversation.
    private openState: { id: string; closed: boolean } | null = null;

    constructor() {
        this.chatInboxStream.messageCreated$
            .pipe(
                filter((event) => event.conversation_id === this.conversationId()),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((event) =>
                this.messages.update((list) =>
                    upsertMessage(list, {
                        id: event.id,
                        role: event.role,
                        content: event.content,
                        actions: event.actions,
                        action: event.action,
                        created_at: event.created_at,
                        // The inbox event carries no run id; the next page of messages fills it in.
                        session_id: null,
                        author_user_id: event.author_user_id,
                        author_name: event.author_name,
                        visible_name: event.visible_name,
                    })
                )
            );
    }

    /** Phones: the thread screen's Back, where the focus goes as the thread pushes in. */
    focusBack(): void {
        this.header()?.focusBack();
    }

    focusComposer(): void {
        this.composer()?.focus();
    }

    claim(conversation: ChatConversation): void {
        this.conversationActions.takeOver(conversation);
    }

    onOperatorMessageSent({ conversationId, message }: ChatOperatorReplySent): void {
        if (this.conversationId() === conversationId) this.messages.update((list) => upsertMessage(list, message));
    }

    // At the bottom a column-reverse scroller sits at 0: a scroll event there (a browser clamp when the thread
    // changes) is not the user scrolling up.
    onThreadScroll(): void {
        this.hasUserScrolled ||= (this.threadScroller()?.nativeElement.scrollTop ?? 0) !== 0;
    }

    loadOlderMessages(): void {
        const id = this.conversationId();
        const oldest = this.messages()[0];
        if (!oldest || this.isLoadingOlder()) return;
        this.isLoadingOlder.set(true);
        // Another thread opened meanwhile (even A → B → A) must not get this page prepended to its fresh start.
        const epoch = this.threadEpoch;
        let landed = false;
        this.olderRequest = this.chatApi
            .getMessages(id, oldest.id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (page) => {
                    if (epoch !== this.threadEpoch) return;
                    landed = true;
                    this.messages.update((list) => page.reduce(upsertMessage, list));
                    this.hasOlderMessages.set(page.length === CHAT_MESSAGES_PAGE_SIZE);
                },
                error: (error: HttpErrorResponse) => {
                    this.isLoadingOlder.set(false);
                    this.toastService.error(extractHttpErrorMessage(error));
                },
                complete: () => {
                    this.isLoadingOlder.set(false);
                    // A page too short to push the sentinel out of view gets no new intersection: check after render.
                    // A page that added nothing older (all already listed) ends the chain.
                    if (landed && this.messages()[0]?.id !== oldest.id) {
                        afterNextRender(() => this.loadOlderIfSentinelInView(), { injector: this.injector });
                    }
                },
            });
    }

    /**
     * Who wrote an operator message: "You" alone on the user's own; else their name, or "Operator #7" while the name is
     * not known, then the name visitors saw on it when that was another one: "Bea Agent · as Mike". Operators only see
     * this line.
     */
    operatorLabel(message: ChatOperatorMessage): string {
        if (this.isMine(message)) return 'You';
        const author = this.operatorAuthor(message);
        const visibleName = message.visible_name;
        return visibleName && visibleName !== message.author_name ? `${author} · as ${visibleName}` : author;
    }

    /** Who wrote a message, shown above it: "Visitor", "Assistant", or the operator's label. */
    authorLabel(message: ChatOperatorMessage): string {
        if (message.role === 'operator') return this.operatorLabel(message);
        return message.role === 'user' ? 'Visitor' : 'Assistant';
    }

    /** A message's or the hand-off's time relative to now: "now", "6m ago", "2:05 PM", "Yesterday"… */
    relativeTime(iso: string): string {
        return messageTime(iso, this.now(), this.locale, this.displayZone());
    }

    /** The same time in words for a screen reader, steady while the clock ticks: "today at 2:05 PM". */
    relativeTimeLabel(iso: string): string {
        return conversationTimeLabel(iso, this.now(), this.locale, this.displayZone());
    }

    /** The message's action payloads as JSON; null when it carries none. */
    rawData(message: ChatOperatorMessage): string | null {
        const { action, actions } = message;
        if (!action && !actions?.length) return null;
        const raw: Record<string, unknown> = {};
        if (action) raw['action'] = action;
        if (actions?.length) raw['actions'] = actions;
        return JSON.stringify(raw, null, 2);
    }

    /**
     * Why an action's control does nothing here, said on hover; null when it works: a link on an open test chat, a
     * reply's send while it sends. `isSendableReply`: its message is the reply whose actions send now, as the template
     * reads it.
     */
    protected actionBlockedReason(control: MessageActionControl, isSendableReply: boolean): string | null {
        if (control.kind === 'inert') return 'Works in the website widget only';
        const works = control.kind === 'link' ? this.canOpenActionLinks() : isSendableReply;
        return works ? null : 'Works on the latest bot reply of an open test chat';
    }

    /**
     * An action control's hint: on a test chat, where Raw data shows, the action as the bot sent it; then, a blank line
     * below, why it is disabled. Null when there is neither.
     */
    protected actionTooltip(control: MessageActionControl, blockedReason: string | null): string | null {
        const json = this.actionJsonHints().get(control) ?? null;
        return json && blockedReason ? `${json}\n\n${blockedReason}` : (json ?? blockedReason);
    }

    /**
     * The keyboard focus of an action control shows its hint, which is on the control's wrapper: a tooltip shows on
     * its own host's focus only. A click's focus shows none, as `app-button` does: the pointer already shows it.
     */
    protected showActionHintOnKeyboardFocus(hint: MatTooltip, event: FocusEvent): void {
        if (event.target instanceof Element && event.target.matches(':focus-visible')) hint.show();
    }

    /** A clicked action: what the widget would send for it, sent as the visitor. Links and inert controls send nothing. */
    protected sendAction(control: MessageActionControl): void {
        if (control.kind === 'send') this.composer()?.sendVisitorAction(control.text, control.action);
    }

    /** Opens or closes a message's raw data, under its buttons. */
    toggleRaw(messageId: string): void {
        this.openRawIds.update((ids) => toggledId(ids, messageId));
    }

    /**
     * Shows a long visitor message in full, or its first lines again, without moving the thread around it: opening
     * keeps the text's top where it was, so reading goes on below the fade; closing keeps the button under the pointer.
     */
    protected toggleExpanded(messageId: string, text: HTMLElement, button: HTMLElement): void {
        const anchor = this.expandedMessageIds().has(messageId) ? button : text;
        const anchorTop = anchor.getBoundingClientRect().top;
        this.expandedMessageIds.update((ids) => toggledId(ids, messageId));
        afterNextRender(
            () => {
                const scroller = this.threadScroller()?.nativeElement;
                if (scroller) scroller.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
            },
            { injector: this.injector }
        );
    }

    /** The id of a visitor message's text, which its Show more button controls. */
    protected messageTextId(messageId: string): string {
        return `chat-message-text-${messageId}`;
    }

    /** The id of a message's raw data panel, which its Raw data button controls. */
    rawPanelId(messageId: string): string {
        return `chat-message-raw-${messageId}`;
    }

    sessionLink(message: ChatOperatorMessage): unknown[] | null {
        const graphId = this.binding()?.graph_id;
        return message.session_id && graphId && this.canReadFlows()
            ? ['/graph', graphId, 'session', message.session_id]
            : null;
    }

    private isMine(message: ChatOperatorMessage): boolean {
        const authorId = message.author_user_id;
        return authorId !== null && authorId === this.profileService.currentUserSignal()?.id;
    }

    private operatorAuthor(message: ChatOperatorMessage): string {
        const authorId = message.author_user_id;
        if (authorId === null) return message.author_name || '—';
        return operatorName(authorId, message.author_name);
    }

    // A reload of the same thread (a reconnect) merges into what is shown; only another conversation starts empty.
    private loadThread(id: string): void {
        if (id !== this.threadId) {
            this.threadId = id;
            this.restartPaging();
            this.hasUserScrolled = false;
            this.messages.set([]);
            this.hasOlderMessages.set(false);
        }
        this.chatApi
            .getMessages(id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (page) => {
                    if (this.conversationId() !== id) return;
                    this.messages.set(page.reduce(upsertMessage, this.withoutGapBefore(this.messages(), page)));
                    this.hasOlderMessages.set(page.length === CHAT_MESSAGES_PAGE_SIZE);
                },
                error: (error: HttpErrorResponse) => this.toastService.error(extractHttpErrorMessage(error)),
            });
    }

    /**
     * The shown messages a fresh newest page can merge with. A full page sharing none of them may sit above a hole
     * (more than a page arrived while the stream was down): the shown ones older than the page go, so paging back
     * from the page fetches them again in order; newer ones (streamed since the page was read) stay.
     */
    private withoutGapBefore(shown: ChatOperatorMessage[], page: ChatOperatorMessage[]): ChatOperatorMessage[] {
        if (page.length < CHAT_MESSAGES_PAGE_SIZE || !shown.length) return shown;
        const pageIds = new Set(page.map((message) => message.id));
        if (shown.some((message) => pageIds.has(message.id))) return shown;
        // An older page on its way was asked for before the dropped messages: it would rebuild the hole.
        this.restartPaging();
        const pageStart = Math.min(...page.map((message) => microseconds(message.created_at)));
        return shown.filter((message) => microseconds(message.created_at) >= pageStart);
    }

    // Drops an older page still on its way: it belongs to messages no longer shown.
    private restartPaging(): void {
        this.threadEpoch++;
        this.olderRequest?.unsubscribe();
        this.olderRequest = null;
        this.isLoadingOlder.set(false);
    }

    private loadOlderIfSentinelInView(): void {
        const sentinel = this.olderSentinel()?.nativeElement;
        const root = this.threadScroller()?.nativeElement;
        if (!sentinel || !root || !this.hasUserScrolled || !this.hasOlderMessages()) return;
        const sentinelBox = sentinel.getBoundingClientRect();
        const rootBox = root.getBoundingClientRect();
        if (sentinelBox.bottom > rootBox.top && sentinelBox.top < rootBox.bottom) this.loadOlderMessages();
    }
}

/** The ids with `id` added, or taken out when it is there already. */
function toggledId(ids: ReadonlySet<string>, id: string): ReadonlySet<string> {
    const next = new Set(ids);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
}
