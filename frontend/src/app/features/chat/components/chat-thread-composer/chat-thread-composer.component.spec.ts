import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA, EnvironmentProviders, Provider, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { JsonEditorComponent } from '@shared/components';
import { ChatSendKey } from '@shared/models';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';
import { NEVER, of, Subject, throwError } from 'rxjs';

import { PLATFORM_IS_MAC } from '../../../../core/services/platform-is-mac.token';
import { ProfileService } from '../../../../services/auth/profile.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { ChatConversation, ChatOperatorMessage, ChatSendResult } from '../../models/chat.model';
import { ChatApiService } from '../../services/chat-api.service';
import { ChatConversationActionsService } from '../../services/chat-conversation-actions.service';
import { ChatInboxStreamService } from '../../services/chat-inbox-stream.service';
import { ChatThreadComposerComponent } from './chat-thread-composer.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const row = (overrides: Partial<ChatConversation> = {}): ChatConversation => ({
    id: 'c-1',
    binding_id: 'b-1',
    mode: 'bot',
    state: 'idle',
    is_test: true,
    assigned_operator_id: null,
    tokens_used: 0,
    turns: 0,
    tokens_today: 0,
    turns_today: 0,
    last_message_at: null,
    last_message_preview: '',
    handoff_reason: '',
    handoff_at: null,
    claimed_at: null,
    visitor_number: 1,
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

let fixture: ComponentFixture<ChatThreadComposerComponent>;
const readyEpoch = signal(0);
const conversationActions = { refresh: vi.fn() };
// The signed-in user; `chat_send_key` is the one preference the composer reads.
const currentUser = signal<{ id: number; preferences: { general: { chat_send_key?: ChatSendKey } } }>({
    id: 3,
    preferences: { general: {} },
});

const host = (): HTMLElement => fixture.nativeElement;
const input = (): HTMLTextAreaElement => host().querySelector('textarea') as HTMLTextAreaElement;
const roleButtons = () => Array.from(host().querySelectorAll<HTMLButtonElement>('.composer__role'));

function setInputs(inputs: Record<string, unknown>): void {
    Object.entries(inputs).forEach(([name, value]) => fixture.componentRef.setInput(name, value));
    fixture.detectChanges();
}

const draft = (): string => input().value;

function type(value: string): void {
    input().value = value;
    input().dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

const sendButton = (): HTMLButtonElement => host().querySelector('.composer__send') as HTMLButtonElement;
const takeOverButton = (): HTMLButtonElement | null =>
    host().querySelector<HTMLButtonElement>('.composer__take-over-button');

function openExtraData(): void {
    (host().querySelector('.composer__extra-toggle') as HTMLButtonElement).click();
    fixture.detectChanges();
}

/** Typing in the editor: Monaco does not run in jsdom, so its change output is emitted as the editor would. */
function typeExtraData(value: string): void {
    const editor = fixture.debugElement.query(By.directive(JsonEditorComponent))
        .componentInstance as JsonEditorComponent;
    editor.onJsonChange(value);
    fixture.detectChanges();
}

function pressEnter(): void {
    press({ key: 'Enter' });
}

/** A keydown in the message field; returns whether the composer kept the field from handling it. */
function press(init: KeyboardEventInit): boolean {
    const event = new KeyboardEvent('keydown', { ...init, cancelable: true });
    input().dispatchEvent(event);
    fixture.detectChanges();
    return event.defaultPrevented;
}

/** The composer on the given chat API; the rest of the page is stubbed. */
function createComposer(chatApiProviders: (Provider | EnvironmentProviders)[]): void {
    vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    vi.clearAllMocks();
    currentUser.set({ id: 3, preferences: { general: {} } });
    TestBed.configureTestingModule({
        imports: [ChatThreadComposerComponent],
        providers: [
            ...chatApiProviders,
            { provide: ChatInboxStreamService, useValue: { readyEpoch } },
            { provide: ToastService, useValue: { error: vi.fn() } },
            { provide: ChatConversationActionsService, useValue: conversationActions },
            { provide: ProfileService, useValue: { currentUserSignal: currentUser } },
            { provide: PLATFORM_IS_MAC, useValue: false },
        ],
    });
    // Monaco does not run in jsdom: as in the editor's own spec, its host renders as an unknown element.
    TestBed.overrideComponent(JsonEditorComponent, {
        remove: { imports: [MonacoEditorModule, FormsModule] },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    fixture = TestBed.createComponent(ChatThreadComposerComponent);
}

afterEach(() => vi.unstubAllGlobals());

describe('ChatThreadComposerComponent', () => {
    // The desk's limits never arrive here: before they do, the composer leaves every check to the server.
    const chatApi = { sendAsVisitor: vi.fn(), reply: vi.fn(), getVisitorConversation: vi.fn(() => NEVER) };

    beforeEach(() => createComposer([{ provide: ChatApiService, useValue: chatApi }]));

    it('sends a visitor message with its extra data on the public path', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'forwarded_to_operator' }));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        expect(chatApi.sendAsVisitor).toHaveBeenLastCalledWith('c-1', 'vt-1', 'hello', {});

        setInputs({ conversation: row({ id: 'c-2' }) });
        openExtraData();
        typeExtraData('{"plan": "pro"}');
        type('again');
        pressEnter();
        expect(chatApi.sendAsVisitor).toHaveBeenLastCalledWith('c-2', 'vt-1', 'again', {
            chat_extra_data: { plan: 'pro' },
        });
        expect(chatApi.reply).not.toHaveBeenCalled();
    });

    it('with Ctrl+Enter as my send key, Enter adds a line and Ctrl+Enter sends', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'processing' }));
        currentUser.set({ id: 3, preferences: { general: { chat_send_key: 'ctrl_enter' } } });
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');

        expect(press({ key: 'Enter' })).toBe(false);
        expect(chatApi.sendAsVisitor).not.toHaveBeenCalled();

        expect(press({ key: 'Enter', ctrlKey: true })).toBe(true);
        expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-1', 'vt-1', 'hello', {});
    });

    it('refuses extra data that is not a JSON object and sends nothing', () => {
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        openExtraData();
        for (const value of ['[1, 2]', '"text"', '{not json', 'null']) {
            typeExtraData(value);
            type('hello');
            pressEnter();
            expect(chatApi.sendAsVisitor).not.toHaveBeenCalled();
            expect(sendButton().disabled).toBe(true);
        }
    });

    it('replies as the operator only once the conversation is claimed', () => {
        const sent = { id: 'm-2', role: 'operator', content: 'hi' } as ChatOperatorMessage;
        chatApi.reply.mockReturnValue(of(sent));
        const claimRequested = vi.fn();
        const operatorMessageSent = vi.fn();
        fixture.componentInstance.claimRequested.subscribe(claimRequested);
        fixture.componentInstance.operatorMessageSent.subscribe(operatorMessageSent);
        setInputs({ conversation: row({ is_test: false, mode: 'human', assigned_operator_id: 7 }) });

        expect(host().querySelector('textarea')).toBeNull();
        takeOverButton()?.click();
        expect(claimRequested).toHaveBeenCalledTimes(1);

        setInputs({
            conversation: row({ is_test: false, mode: 'human', assigned_operator_id: 3 }),
            isClaimedByMe: true,
        });
        type('hi');
        pressEnter();
        expect(chatApi.reply).toHaveBeenCalledWith('c-1', 'hi');
        expect(chatApi.sendAsVisitor).not.toHaveBeenCalled();
        expect(operatorMessageSent).toHaveBeenCalledWith({ conversationId: 'c-1', message: sent });
    });

    it('lands an operator reply in the conversation it was sent on and keeps the next draft after a switch', () => {
        const reply$ = new Subject<ChatOperatorMessage>();
        chatApi.reply.mockReturnValue(reply$);
        const operatorMessageSent = vi.fn();
        fixture.componentInstance.operatorMessageSent.subscribe(operatorMessageSent);
        const claimed = { mode: 'human' as const, assigned_operator_id: 3, is_test: false };
        setInputs({ conversation: row({ id: 'c-a', ...claimed }), isClaimedByMe: true });
        type('for A');
        pressEnter();

        setInputs({ conversation: row({ id: 'c-b', ...claimed }) });
        expect(draft()).toBe('');
        expect(input().disabled).toBe(false);
        type('draft for B');

        const sent = { id: 'm-a', role: 'operator', content: 'for A' } as ChatOperatorMessage;
        reply$.next(sent);
        fixture.detectChanges();
        expect(operatorMessageSent).toHaveBeenCalledWith({ conversationId: 'c-a', message: sent });
        expect(draft()).toBe('draft for B');
    });

    it('locks the visitor input while the bot replies and until the stream reports the conversation idle again', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'processing' } as ChatSendResult));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        expect(input().disabled).toBe(true);

        setInputs({ conversation: row({ state: 'processing' }) });
        expect(input().disabled).toBe(true);

        setInputs({ conversation: row({ state: 'idle' }) });
        expect(input().disabled).toBe(false);
    });

    it('drops the send lock when the stream reconnects', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'processing' } as ChatSendResult));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        expect(input().disabled).toBe(true);

        readyEpoch.update((value) => value + 1);
        fixture.detectChanges();
        expect(input().disabled).toBe(false);
    });

    it('keeps the draft through a stream update of the open conversation', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'forwarded_to_operator' }));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        type('next');

        setInputs({ conversation: row({ mode: 'awaiting_human' }) });
        expect(draft()).toBe('next');
    });

    it('sends no extra data typed on another conversation', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'forwarded_to_operator' }));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        openExtraData();
        typeExtraData('{"plan": "pro"}');

        setInputs({ conversation: row({ id: 'c-2' }) });
        type('hello');
        pressEnter();
        expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-2', 'vt-1', 'hello', {});
    });

    it('still sends the extra data typed before the editor was collapsed', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'forwarded_to_operator' }));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        openExtraData();
        typeExtraData('{"plan": "pro"}');
        openExtraData();

        type('hello');
        pressEnter();
        expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-1', 'vt-1', 'hello', {
            chat_extra_data: { plan: 'pro' },
        });
    });

    it('offers no writing as the visitor on a real conversation, nor on a test one without a visitor token', () => {
        setInputs({ conversation: row({ is_test: false }) });
        expect(roleButtons()).toEqual([]);

        setInputs({ conversation: row({ id: 'c-2' }), visitorToken: undefined });
        expect(roleButtons()[0].disabled).toBe(true);
        expect(roleButtons()[1].getAttribute('aria-pressed')).toBe('true');
    });

    describe('on a conversation closed meanwhile', () => {
        const closedRefusal = () =>
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: {
                            type: 'client_error',
                            errors: [
                                {
                                    code: 'conversation_closed',
                                    detail: 'Conversation is closed',
                                    attr: null,
                                    context: { close_reason: 'ended' },
                                },
                            ],
                        },
                    })
            );

        it('has the conversation fetched again when the reply is refused, so the thread turns read-only', () => {
            chatApi.reply.mockReturnValueOnce(closedRefusal());
            setInputs({ conversation: row({ is_test: false, mode: 'human' }), isClaimedByMe: true });
            type('hi');
            pressEnter();
            expect(conversationActions.refresh).toHaveBeenCalledWith('c-1');
        });

        it('does the same for a visitor message on a closed test conversation', () => {
            chatApi.sendAsVisitor.mockReturnValueOnce(closedRefusal());
            setInputs({ conversation: row(), visitorToken: 'vt-1' });
            type('hi');
            pressEnter();
            expect(conversationActions.refresh).toHaveBeenCalledWith('c-1');
        });

        it('fetches nothing again for any other refusal', () => {
            chatApi.reply.mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 500 })));
            setInputs({ conversation: row({ is_test: false, mode: 'human' }), isClaimedByMe: true });
            type('hi');
            pressEnter();
            expect(conversationActions.refresh).not.toHaveBeenCalled();
        });
    });
});

// The real chat API against HttpTestingController: what reaches the chat service is what is pinned.
describe('ChatThreadComposerComponent, writing as the visitor within the desk limits', () => {
    const MESSAGES_URL = '/chat/public/v1/conversations/c-1/messages';
    let http: HttpTestingController;

    /** The open conversation's state, read as its visitor: where the composer learns the desk limits. */
    function limitsRequest(): TestRequest {
        const request = http.expectOne({ method: 'GET', url: '/chat/public/v1/conversations/c-1' });
        expect(request.request.headers.get('Authorization')).toBe('Bearer vt-1');
        return request;
    }

    /** The state as the chat service returns it; the composer reads the two limits only. */
    const conversationState = (limits: { max_message_length?: number; extra_data_max_bytes?: number }) => ({
        mode: 'bot',
        state: 'idle',
        status: 'open',
        close_reason: null,
        closed_at: null,
        bot_display_name: 'Assistant',
        operator_display_name: 'Support',
        capabilities: ['stop'],
        action_max_bytes: 4096,
        max_message_length: 1000,
        extra_data_max_bytes: 1000,
        ...limits,
    });

    /** Answers the read; the composer takes the answer up a moment later, so the next step waits for it. */
    async function answerLimitsRead(answer: (request: TestRequest) => void): Promise<void> {
        answer(limitsRequest());
        await fixture.whenStable();
        fixture.detectChanges();
    }

    const deskAllows = (limits: { max_message_length?: number; extra_data_max_bytes?: number }) =>
        answerLimitsRead((request) => request.flush(conversationState(limits)));

    /** The bodies of the visitor messages POSTed so far, each answered as accepted. */
    function sentMessages(): unknown[] {
        return http.match({ method: 'POST', url: MESSAGES_URL }).map((request) => {
            request.flush({ message_id: 'm-1', state: 'processing' });
            return request.request.body;
        });
    }

    beforeEach(() => {
        createComposer([
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { chatApiUrl: '/chat/' } },
        ]);
        http = TestBed.inject(HttpTestingController);
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
    });

    afterEach(() => http.verify());

    it.each<{ case: string; draft: string; sent: object[] }>([
        // Counted in characters as the server counts them: an emoji is one, not two UTF-16 units.
        { case: 'sends five emoji', draft: '😀😀😀😀😀', sent: [{ content: '😀😀😀😀😀' }] },
        { case: 'sends nothing for six emoji', draft: '😀😀😀😀😀😀', sent: [] },
        { case: 'sends nothing for six letters', draft: 'abcdef', sent: [] },
    ])('on a desk that allows 5 characters, $case', async ({ draft, sent }) => {
        await deskAllows({ max_message_length: 5 });
        type(draft);
        pressEnter();
        expect(sentMessages()).toEqual(sent);
    });

    it.each<{ case: string; extraData: string; sent: object[] }>([
        {
            // Measured as the server measures it: compact JSON, so the spaces typed do not count.
            case: 'sends 10 bytes of compact JSON typed with spaces',
            extraData: '{ "a": "bc" }',
            sent: [{ content: 'hello', chat_extra_data: { a: 'bc' } }],
        },
        { case: 'refuses 10 characters that are 12 UTF-8 bytes', extraData: '{"a":"éé"}', sent: [] },
        { case: 'refuses 20 bytes', extraData: '{"key":"long value"}', sent: [] },
    ])('on a desk that allows 10 bytes of extra data, $case', async ({ extraData, sent }) => {
        await deskAllows({ extra_data_max_bytes: 10 });
        openExtraData();
        typeExtraData(extraData);
        type('hello');
        pressEnter();
        expect(sentMessages()).toEqual(sent);
        // A refusal is said where invalid extra data is, never silent.
        expect(host().querySelector('[role="alert"]') !== null).toBe(sent.length === 0);
    });

    it('leaves the length to the server when the desk limits cannot be read', async () => {
        await answerLimitsRead((request) =>
            request.flush({ detail: 'Server error.' }, { status: 500, statusText: 'Internal Server Error' })
        );
        // Longer than any desk allows.
        const longDraft = 'a'.repeat(100_001);
        type(longDraft);
        pressEnter();
        expect(sentMessages()).toEqual([{ content: longDraft }]);
    });

    it("holds an operator reply to no desk limit: the limits are the widget visitor's", async () => {
        await deskAllows({ max_message_length: 5 });
        setInputs({ conversation: row({ mode: 'human', assigned_operator_id: 3 }), isClaimedByMe: true });
        roleButtons()[1].click();
        fixture.detectChanges();
        type('abcdef');
        pressEnter();
        const reply = http.expectOne({ method: 'POST', url: '/chat/operator/v1/conversations/c-1/messages' });
        expect(reply.request.body).toEqual({ content: 'abcdef' });
        reply.flush({ id: 'm-2', role: 'operator', content: 'abcdef' });
    });
});
