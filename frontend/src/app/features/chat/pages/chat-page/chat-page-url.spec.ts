import { Location } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { provideLocationMocks, SpyLocation } from '@angular/common/testing';
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ActionCode, ResourceCode } from '@shared/models';
import { NEVER, Observable, of, Subject, throwError } from 'rxjs';

import { PhoneLayoutService } from '../../../../core/services/phone-layout.service';
import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import {
    CHAT_BINDING_DEFAULTS,
    ChatBinding,
    ChatConversation,
    ChatConversationPage,
    ChatInboxMessageEvent,
    ChatOperatorMessage,
} from '../../models/chat.model';
import { ChatApiService, ConversationListParams } from '../../services/chat-api.service';
import { ChatBindingActionsService } from '../../services/chat-binding-actions.service';
import { ChatDesksStorageService } from '../../services/chat-desks-storage.service';
import { ChatInboxStreamService } from '../../services/chat-inbox-stream.service';
import { ConversationListPreferencesService } from '../../services/conversation-list-preferences.service';
import { DeskDrawerService } from '../../services/desk-drawer.service';
import { URL_WRITE_DELAY_MS } from '../../services/open-conversation.service';
import { ChatPageComponent } from './chat-page.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

class IntersectionObserverStub {
    observe(): void {}
    disconnect(): void {}
}

@Component({ template: '' })
class OtherPageComponent {}

const row = (id: string, overrides: Partial<ChatConversation> = {}): ChatConversation => ({
    id,
    binding_id: 'b-1',
    mode: 'bot',
    state: 'idle',
    is_test: false,
    assigned_operator_id: null,
    tokens_used: 0,
    turns: 0,
    tokens_today: 0,
    turns_today: 0,
    last_message_at: '2026-10-10T10:00:00Z',
    last_message_preview: id,
    handoff_reason: '',
    handoff_at: null,
    claimed_at: null,
    visitor_number: Number(id.replace(/\D/g, '')) || 1,
    chat_user_id: null,
    assigned_operator_name: null,
    last_message_role: 'user',
    last_message_author_user_id: null,
    last_message_author_name: null,
    visitor_waiting_since: null,
    status: 'open',
    close_reason: null,
    closed_at: null,
    closed_by_user_id: null,
    closed_by_name: null,
    ...overrides,
});

const binding: ChatBinding = {
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    id: 'b-1',
    org_id: 1,
    graph_id: 5,
    name: 'Support',
    bot_display_name: 'Support',
    public_key: 'pk',
    is_active: true,
    token_budget_per_conversation: 1000,
    daily_token_budget: 1_000_000,
    broken_reason: null,
    contract_errors: [],
    created_at: '',
    updated_at: '',
};

// Newest first in Bot: c-1 on top.
const BOT_ROWS = [1, 2, 3, 4].map((number) =>
    row(`c-${number}`, { last_message_at: `2026-10-10T1${9 - number}:00:00Z` })
);

const DESKS: ChatBinding[] = [binding, { ...binding, id: 'b-2', name: 'Sales' }];

const LIST = '/chat-bindings/all';

/** The chat page against the real router, list and history: what the URL and the browser's back and forward do. */
describe('ChatPageComponent and the URL', () => {
    const isPhone = signal(false);
    let respond: (params: ConversationListParams) => Observable<ChatConversationPage> = () => NEVER;
    const conversationUpdated$ = new Subject<ChatConversation>();
    const readyEpoch = signal(0);
    const chatApi = {
        getBindings: vi.fn(() => of(DESKS)),
        getMyAliases: vi.fn(() => of([])),
        getConversations: vi.fn((params: ConversationListParams) => respond(params)),
        getMessages: vi.fn(() => of([] as ChatOperatorMessage[])),
        issueVisitorToken: vi.fn(() => NEVER),
        // Answered, so a test chat's composer settles; no spec here sends a message.
        getVisitorConversation: vi.fn(() => of({ max_message_length: 4000, extra_data_max_bytes: 8192 })),
        createTestConversation: vi.fn(),
        // By default the server does not know the id either.
        getConversation: vi.fn(
            (): Observable<ChatConversation> => throwError(() => new HttpErrorResponse({ status: 404 }))
        ),
    };
    const toast = { error: vi.fn(), success: vi.fn() };
    let harness: RouterTestingHarness;
    let location: SpyLocation;

    const host = (): HTMLElement => harness.fixture.nativeElement as HTMLElement;
    const page = (): ChatPageComponent => harness.routeDebugElement!.componentInstance as ChatPageComponent;
    const rows = (): HTMLButtonElement[] =>
        Array.from(host().querySelectorAll<HTMLButtonElement>('button.conversation-row'));
    /**
     * Bot lists `botRows`, the other sections nothing, unless `bySection` says otherwise for a section of a desk (null
     * for every desk; an observable answers when it emits).
     */
    function listing(
        botRows: ChatConversation[],
        bySection?: (
            section: string,
            desk: string | null
        ) => ChatConversation[] | Observable<ChatConversationPage> | null | undefined
    ): void {
        respond = (params) => {
            const custom = bySection?.(params.section, params.binding ?? null);
            if (custom === null) return NEVER;
            if (custom instanceof Observable) return custom;
            const results = custom ?? (params.section === 'bot' ? botRows : []);
            return of({ results, next_cursor: null });
        };
    }

    async function settle(): Promise<void> {
        await harness.fixture.whenStable();
        harness.detectChanges();
        await harness.fixture.whenStable();
        harness.detectChanges();
    }

    /** Waits out the wider screens' write delay. */
    async function rest(): Promise<void> {
        await new Promise((resolve) => setTimeout(resolve, URL_WRITE_DELAY_MS));
        await settle();
    }

    async function open(url: string): Promise<void> {
        await harness.navigateByUrl(url);
        await settle();
        location.urlChanges = [];
    }

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.stubGlobal('IntersectionObserver', IntersectionObserverStub);
        Element.prototype.scrollIntoView = vi.fn();
        vi.clearAllMocks();
        localStorage.clear();
        isPhone.set(false);
        listing(BOT_ROWS);
        TestBed.configureTestingModule({
            // Routed only, the page would compile outside TestBed, which then never resets what Angular cached about
            // its standalone imports: a later spec in the same worker overriding one of them (the composer's JSON
            // editor) would be ignored.
            imports: [ChatPageComponent],
            providers: [
                provideRouter(
                    [
                        {
                            path: 'chat-bindings',
                            // The desks shell provides it around the page.
                            providers: [DeskDrawerService],
                            children: [
                                { path: 'all', component: ChatPageComponent },
                                { path: ':bindingId', component: ChatPageComponent },
                            ],
                        },
                        { path: 'agents', component: OtherPageComponent },
                    ],
                    // As the app binds them: the desk id reaches the page's input.
                    withComponentInputBinding()
                ),
                provideLocationMocks(),
                { provide: ChatApiService, useValue: chatApi },
                {
                    provide: ChatInboxStreamService,
                    useValue: {
                        conversationUpdated$,
                        messageCreated$: new Subject<ChatInboxMessageEvent>(),
                        readyEpoch,
                        status: signal('open'),
                        waitingCountFor: () => 0,
                    },
                },
                { provide: ChatBindingActionsService, useValue: {} },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 3 }) } },
                {
                    provide: PermissionsService,
                    useValue: { can: (resource: ResourceCode, action: ActionCode) => action !== ActionCode.Delete },
                },
                { provide: ToastService, useValue: toast },
                { provide: PhoneLayoutService, useValue: { isPhone } },
            ],
        });
        TestBed.inject(ActiveOrgService).set(1);
        TestBed.inject(ChatDesksStorageService).reload();
        // The rows these specs move through are Bot's: the user keeps only Bot open.
        TestBed.inject(ConversationListPreferencesService).setOpenSections(['bot']);
        location = TestBed.inject(Location) as SpyLocation;
        harness = await RouterTestingHarness.create();
        // As the app's initial navigation does: back and forward reach the router.
        TestBed.inject(Router).setUpLocationChangeListener();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
        delete (Element.prototype as Partial<Element>).scrollIntoView;
    });

    it("closes the previous org's conversation on an org switch on All desks, its id out of the URL before anything reads it", async () => {
        await open(`${LIST}?conversation=c-2`);
        expect(page().selected()?.id).toBe('c-2');

        TestBed.inject(ActiveOrgService).set(2);
        harness.detectChanges();
        expect(page().selected()).toBeNull();
        expect(host().querySelector('app-chat-thread-composer')).toBeNull();

        // The org switch reads the URL to return to only after its own requests: the id is gone by then.
        await settle();
        expect(TestBed.inject(Router).url).toBe(LIST);
        expect(location.urlChanges).toEqual([`replace: ${LIST}`]);
        expect(toast.error).not.toHaveBeenCalled();
    });

    /** The router takes a move through history up a macrotask later. */
    async function historyMove(move: () => void): Promise<void> {
        move();
        await new Promise((resolve) => setTimeout(resolve));
        await settle();
    }

    it('reopens on a reload a test conversation Inbox cannot list: the server says what it is, the column moves to Bot Testing', async () => {
        TestBed.inject(ConversationListPreferencesService).setMineOnly(true);
        listing([], (section) => (section === 'test' ? [row('t-7', { is_test: true })] : []));
        chatApi.getConversation.mockReturnValueOnce(of(row('t-7', { is_test: true })));

        await open(`${LIST}?conversation=t-7`);

        expect(page().selected()?.id).toBe('t-7');
        expect(host().querySelector('app-conversation-list-tabs button[aria-pressed="true"]')?.textContent).toContain(
            'Bot Testing'
        );
        expect(toast.error).not.toHaveBeenCalled();
        expect(location.path()).toBe(`${LIST}?conversation=t-7`);
        // For this column only: the remembered tab and Mine are not overwritten.
        const preferences = TestBed.inject(ConversationListPreferencesService);
        expect(preferences.tab()).toBe('inbox');
        expect(preferences.isMineOnly()).toBe(true);
    });

    it("opens on a reload a conversation whose section's list failed to load: fetched by id, not left loading", async () => {
        listing(BOT_ROWS, (section) =>
            section === 'bot' ? throwError(() => new HttpErrorResponse({ status: 500 })) : undefined
        );
        chatApi.getConversation.mockReturnValueOnce(of(BOT_ROWS[2]));

        await open(`${LIST}?conversation=c-3`);

        expect(chatApi.getConversation).toHaveBeenCalledWith('c-3');
        expect(page().selected()?.id).toBe('c-3');
        expect(location.path()).toBe(`${LIST}?conversation=c-3`);
    });

    it("reopens on a reload a closed conversation past Closed's first page: asked for by id once, opened read-only", async () => {
        chatApi.getConversation.mockReturnValueOnce(
            of(
                row('c-old', {
                    status: 'closed',
                    close_reason: 'resolved',
                    closed_at: '2026-10-10T12:00:00Z',
                    closed_by_user_id: 7,
                    closed_by_name: 'Mike',
                })
            )
        );

        await open(`${LIST}?conversation=c-old`);

        expect(chatApi.getConversation).toHaveBeenCalledTimes(1);
        expect(chatApi.getConversation).toHaveBeenCalledWith('c-old');
        expect(page().selected()?.id).toBe('c-old');
        expect(location.path()).toBe(`${LIST}?conversation=c-old`);
        expect(toast.error).not.toHaveBeenCalled();
        expect(chatApi.getMessages).toHaveBeenCalledWith('c-old');
        // Closed: nothing can be sent on it.
        expect(host().querySelector('app-chat-thread-composer')).toBeNull();
    });

    it("opens, after a move through history to another desk, that desk's own conversation from its URL, writing nothing", async () => {
        listing([], (section, desk) =>
            section === 'bot' ? [row(desk === 'b-2' ? 'c-2' : 'c-1', { binding_id: desk ?? 'b-1' })] : []
        );
        await open('/chat-bindings/b-2?conversation=c-2');
        await open('/chat-bindings/b-1?conversation=c-1');
        expect(page().selected()?.id).toBe('c-1');

        await historyMove(() => location.back());

        expect(location.path()).toBe('/chat-bindings/b-2?conversation=c-2');
        expect(page().selected()?.id).toBe('c-2');
        expect(toast.error).not.toHaveBeenCalled();
        expect(location.urlChanges).toEqual([]);
    });

    it('writes nothing when the conversation already open is picked again', async () => {
        await open(LIST);
        rows()[0].click();
        await rest();
        expect(location.urlChanges).toEqual([`replace: ${LIST}?conversation=c-1`]);

        rows()[0].click();
        await rest();
        expect(location.urlChanges).toEqual([`replace: ${LIST}?conversation=c-1`]);
    });

    it("does not open another desk's conversation on a desk page, from a live update nor from the list", async () => {
        const botPage$ = new Subject<ChatConversationPage>();
        listing([], (section, desk) => (section === 'bot' && desk === 'b-2' ? botPage$ : undefined));
        // A hand-made link: c-1 is b-1's.
        await open('/chat-bindings/b-2?conversation=c-1');

        conversationUpdated$.next(row('c-1', { binding_id: 'b-1' }));
        harness.detectChanges();
        expect(page().selected()).toBeNull();

        botPage$.next({ results: [row('c-2', { binding_id: 'b-2' })], next_cursor: null });
        await settle();
        expect(page().selected()).toBeNull();
        expect(toast.error).toHaveBeenCalled();
        expect(location.path()).toBe('/chat-bindings/b-2');
    });

    it('starts one test chat on the desk it was opened on to try a flow, once that desk is known, and none on coming back to it', async () => {
        const created = row('t-1', {
            binding_id: 'd1',
            is_test: true,
            last_message_at: null,
            last_message_preview: '',
        });
        chatApi.createTestConversation.mockReturnValue(of({ visitor_token: 'vt-1', conversation: created }));
        // The desk was created a moment ago: the list the page holds lacks it, and the fresh list it asks for is late.
        const desks$ = new Subject<ChatBinding[]>();
        chatApi.getBindings.mockReturnValueOnce(desks$);

        await TestBed.inject(Router).navigateByUrl('/chat-bindings/d1', { state: { startTestChat: true } });
        await settle();
        expect(chatApi.createTestConversation).not.toHaveBeenCalled();

        desks$.next([...DESKS, { ...binding, id: 'd1', name: 'Summarize a text', graph_id: 12 }]);
        await settle();
        expect(chatApi.createTestConversation).toHaveBeenCalledTimes(1);
        expect(chatApi.createTestConversation).toHaveBeenCalledWith('d1');
        expect(page().selected()?.id).toBe('t-1');

        // Away and back through history: the page opens again on the same history entry.
        await open('/agents');
        await historyMove(() => location.back());
        expect(location.path()).toMatch(/^\/chat-bindings\/d1/);
        expect(chatApi.createTestConversation).toHaveBeenCalledTimes(1);
    });
});
