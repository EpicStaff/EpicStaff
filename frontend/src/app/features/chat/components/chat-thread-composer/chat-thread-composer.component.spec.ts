import { HttpErrorResponse } from '@angular/common/http';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { JsonEditorComponent } from '@shared/components';
import { ChatSendKey } from '@shared/models';
import { MonacoEditorModule } from 'ngx-monaco-editor-v2';
import { of, Subject, throwError } from 'rxjs';

import { PLATFORM_IS_MAC } from '../../../../core/services/platform-is-mac.token';
import { ProfileService } from '../../../../services/auth/profile.service';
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

describe('ChatThreadComposerComponent', () => {
    let fixture: ComponentFixture<ChatThreadComposerComponent>;
    const readyEpoch = signal(0);
    const chatApi = { sendAsVisitor: vi.fn(), reply: vi.fn() };
    const conversationActions = { refresh: vi.fn() };
    // The signed-in user; `chat_send_key` is the one preference the composer reads.
    const currentUser = signal<{ id: number; preferences: { general: { chat_send_key?: ChatSendKey } } }>({
        id: 3,
        preferences: { general: {} },
    });

    const host = (): HTMLElement => fixture.nativeElement;
    const input = (): HTMLTextAreaElement => host().querySelector('textarea') as HTMLTextAreaElement;
    const roleButtons = () => Array.from(host().querySelectorAll<HTMLButtonElement>('.composer__role'));
    const notice = (): string =>
        host().querySelector('[role="status"]')?.textContent?.replace(/\s+/g, ' ').trim() ?? '';

    function setInputs(inputs: Record<string, unknown>): void {
        Object.entries(inputs).forEach(([name, value]) => fixture.componentRef.setInput(name, value));
        fixture.detectChanges();
    }

    // The control, not the DOM: NgModel writes a value back into the input a microtask later.
    const draft = (): string => fixture.componentInstance['message'].value;

    function type(value: string): void {
        input().value = value;
        input().dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    const sendButton = (): HTMLButtonElement => host().querySelector('.composer__send') as HTMLButtonElement;
    const takeOverButton = (): HTMLButtonElement | null =>
        host().querySelector<HTMLButtonElement>('.composer__take-over-button');
    const takeOverNote = (): string | null =>
        host().querySelector('.composer__take-over-note')?.textContent?.trim() ?? null;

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

    const shortcutHint = (): string =>
        host().querySelector('.composer__shortcut')?.textContent?.replace(/\s+/g, ' ').trim() ?? '';

    function useSendKey(sendKey: ChatSendKey): void {
        currentUser.set({ id: 3, preferences: { general: { chat_send_key: sendKey } } });
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        vi.clearAllMocks();
        currentUser.set({ id: 3, preferences: { general: {} } });
        TestBed.configureTestingModule({
            imports: [ChatThreadComposerComponent],
            providers: [
                { provide: ChatApiService, useValue: chatApi },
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
    });

    afterEach(() => vi.unstubAllGlobals());

    it('defaults a test conversation started here to Visitor and sends on the public path', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'processing' }));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        expect(
            roleButtons().map((button) => [button.textContent?.trim(), button.getAttribute('aria-pressed')])
        ).toEqual([
            ['Visitor', 'true'],
            ['Operator', 'false'],
        ]);
        type('hello');
        pressEnter();
        expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-1', 'vt-1', 'hello', {});
        expect(chatApi.reply).not.toHaveBeenCalled();
    });

    describe('send key', () => {
        beforeEach(() => chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'processing' })));

        it('Enter sends by default, and Shift+Enter is left to add a line', () => {
            setInputs({ conversation: row(), visitorToken: 'vt-1' });
            type('hello');

            expect(press({ key: 'Enter', shiftKey: true })).toBe(false);
            expect(chatApi.sendAsVisitor).not.toHaveBeenCalled();

            expect(press({ key: 'Enter' })).toBe(true);
            expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-1', 'vt-1', 'hello', {});
        });

        it('Ctrl+Enter sends with Enter as the send key too', () => {
            setInputs({ conversation: row(), visitorToken: 'vt-1' });
            type('hello');

            expect(press({ key: 'Enter', ctrlKey: true })).toBe(true);
            expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-1', 'vt-1', 'hello', {});
        });

        it('Ctrl+Enter sends and Enter adds a line when chat_send_key is ctrl_enter', () => {
            setInputs({ conversation: row(), visitorToken: 'vt-1' });
            useSendKey('ctrl_enter');
            type('hello');

            expect(press({ key: 'Enter' })).toBe(false);
            expect(chatApi.sendAsVisitor).not.toHaveBeenCalled();

            expect(press({ key: 'Enter', ctrlKey: true })).toBe(true);
            expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-1', 'vt-1', 'hello', {});
        });

        it('does not send on the Enter that confirms an IME composition', () => {
            setInputs({ conversation: row(), visitorToken: 'vt-1' });
            type('こんにちは');

            press({ key: 'Enter', isComposing: true });

            expect(chatApi.sendAsVisitor).not.toHaveBeenCalled();
        });

        it('the composer hint shows the keys in effect', () => {
            setInputs({ conversation: row(), visitorToken: 'vt-1' });
            expect(shortcutHint()).toBe('Shift + Enter — new line');

            useSendKey('ctrl_enter');
            expect(shortcutHint()).toBe('Ctrl + Enter — send');
        });
    });

    it('sends as the operator on the operator path once claimed, and offers Take over in place of the field before that', () => {
        const sent = { id: 'm-2', role: 'operator', content: 'hi' } as ChatOperatorMessage;
        chatApi.reply.mockReturnValue(of(sent));
        const claimRequested = vi.fn();
        const operatorMessageSent = vi.fn();
        fixture.componentInstance.claimRequested.subscribe(claimRequested);
        fixture.componentInstance.operatorMessageSent.subscribe(operatorMessageSent);
        setInputs({ conversation: row(), visitorToken: 'vt-1' });

        roleButtons()[1].click();
        fixture.detectChanges();
        expect(host().querySelector('textarea')).toBeNull();
        expect(takeOverButton()?.textContent?.trim()).toBe('Take over');
        takeOverButton()?.click();
        expect(claimRequested).toHaveBeenCalledTimes(1);

        setInputs({ conversation: row({ mode: 'human', assigned_operator_id: 3 }), isClaimedByMe: true });
        expect(fixture.componentInstance.role()).toBe('operator');
        type('hi');
        pressEnter();
        expect(chatApi.reply).toHaveBeenCalledWith('c-1', 'hi');
        expect(chatApi.sendAsVisitor).not.toHaveBeenCalled();
        expect(operatorMessageSent).toHaveBeenCalledWith({ conversationId: 'c-1', message: sent });
    });

    it('fits a field that comes back after the take-over call to the draft it shows', () => {
        // jsdom lays nothing out: a draft of several lines is a field whose content is 60px tall.
        vi.spyOn(HTMLTextAreaElement.prototype, 'scrollHeight', 'get').mockReturnValue(60);
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('one\ntwo\nthree');

        roleButtons()[1].click();
        fixture.detectChanges();
        expect(host().querySelector('textarea')).toBeNull();

        roleButtons()[0].click();
        // After-render hooks run on an application tick, which a fixture's own change detection does not make.
        TestBed.tick();
        expect(draft()).toBe('one\ntwo\nthree');
        expect(input().style.height).toBe('60px');
    });

    it('locks the visitor input while the bot replies and until the stream reports the conversation again', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'processing' } as ChatSendResult));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        expect(input().disabled).toBe(true);
        // The thread says "Bot is replying..." from this.
        expect(fixture.componentInstance.isProcessing()).toBe(true);

        setInputs({ conversation: row({ state: 'processing' }) });
        expect(input().disabled).toBe(true);

        setInputs({ conversation: row({ state: 'idle' }) });
        expect(input().disabled).toBe(false);
        expect(fixture.componentInstance.isProcessing()).toBe(false);
        expect(notice()).toBe('');
    });

    it('shows a 409 as a notice in the live region and keeps the lock', () => {
        chatApi.sendAsVisitor.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: { code: 'run_in_progress', message: 'A reply is still being written.' },
                    })
            )
        );
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        expect(notice()).toContain('A reply is still being written.');
        expect(input().disabled).toBe(true);
        expect(host().querySelector('[role="status"]')?.getAttribute('aria-live')).toBe('polite');
    });

    it('reports a budget-exhausted send and drops the lock on a reconnect', () => {
        const response$ = new Subject<ChatSendResult>();
        chatApi.sendAsVisitor.mockReturnValue(response$);
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        response$.next({ message_id: 'm-1', state: 'budget_exhausted' });
        fixture.detectChanges();
        expect(notice()).toBe('Budget exhausted: the desk answered with its fixed message or handed off.');

        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-2', state: 'processing' }));
        type('again');
        pressEnter();
        expect(input().disabled).toBe(true);
        readyEpoch.update((value) => value + 1);
        fixture.detectChanges();
        expect(input().disabled).toBe(false);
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

    it('keeps the draft and the notice through a stream update of the open conversation', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'forwarded_to_operator' }));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        expect(notice()).toBe('Forwarded to an operator: no run was started.');
        type('next');

        setInputs({ conversation: row({ mode: 'awaiting_human' }) });
        expect(draft()).toBe('next');
        expect(notice()).toBe('Forwarded to an operator: no run was started.');
    });

    it('keeps Visitor disabled while its token is fetched, then links it to why it failed', () => {
        setInputs({ conversation: row(), visitorToken: undefined, visitorTokenPending: true });
        expect(roleButtons()[0].disabled).toBe(true);
        let describedBy = roleButtons()[0].getAttribute('aria-describedby') as string;
        expect(host().querySelector(`#${describedBy}`)?.textContent?.trim()).toBe('Getting a visitor token…');

        setInputs({ visitorTokenPending: false, visitorTokenError: "Couldn't get a visitor token." });
        describedBy = roleButtons()[0].getAttribute('aria-describedby') as string;
        expect(host().querySelector(`#${describedBy}`)?.textContent?.trim()).toBe("Couldn't get a visitor token.");
        expect(roleButtons()[1].hasAttribute('aria-describedby')).toBe(false);

        setInputs({ visitorTokenError: undefined, visitorToken: 'vt-1' });
        expect(roleButtons()[0].disabled).toBe(false);
        expect(host().querySelector('.composer__caption')).toBeNull();
        expect(fixture.componentInstance.role()).toBe('visitor');
    });

    it('sends a JSON object of extra data with every visitor message', () => {
        chatApi.sendAsVisitor.mockReturnValue(of({ message_id: 'm-1', state: 'forwarded_to_operator' }));
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        openExtraData();
        typeExtraData('{"plan": "pro"}');
        type('hello');
        pressEnter();
        expect(chatApi.sendAsVisitor).toHaveBeenCalledWith('c-1', 'vt-1', 'hello', {
            chat_extra_data: { plan: 'pro' },
        });
        expect(host().querySelector('.composer__extra-error')).toBeNull();
    });

    it.each(['[1, 2]', '"text"', '{not json', 'null'])(
        'refuses extra data that is not a JSON object (%s) and sends nothing',
        (value) => {
            setInputs({ conversation: row(), visitorToken: 'vt-1' });
            openExtraData();
            typeExtraData(value);
            type('hello');
            pressEnter();
            expect(chatApi.sendAsVisitor).not.toHaveBeenCalled();
            expect(host().querySelector('.composer__extra-error')?.textContent).toContain('must be a JSON object');
            expect(sendButton().disabled).toBe(true);
            expect(input().disabled).toBe(false);
        }
    );

    it('says under the operator composer which name visitors see, and nothing while writing as the visitor', () => {
        const visibleName = (): string | null =>
            host().querySelector('.composer__visible-name')?.textContent?.trim() ?? null;
        setInputs({ conversation: row({ is_test: false }), isClaimedByMe: true, visibleName: 'Mike' });
        expect(visibleName()).toBe('Visitors see you as Mike');

        setInputs({ visibleName: null });
        expect(visibleName()).toBeNull();

        setInputs({ conversation: row(), visitorToken: 'vt-1', visibleName: 'Mike', isClaimedByMe: false });
        expect(visibleName()).toBeNull();
        roleButtons()[1].click();
        fixture.detectChanges();
        // Not held yet: the call to take it stands in place of the field and its hint row.
        expect(visibleName()).toBeNull();
        setInputs({ isClaimedByMe: true });
        expect(visibleName()).toBe('Visitors see you as Mike');
    });

    it('offers extra data only when writing as the visitor', () => {
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        expect(host().querySelector('.composer__extra-toggle')).not.toBeNull();
        roleButtons()[1].click();
        fixture.detectChanges();
        expect(host().querySelector('.composer__extra-toggle')).toBeNull();

        setInputs({ conversation: row({ id: 'c-2', is_test: false }) });
        expect(host().querySelector('.composer__extra-toggle')).toBeNull();
    });

    it('names the refused field of a 400 validation_error instead of the generic message', () => {
        chatApi.sendAsVisitor.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 400,
                        error: {
                            code: 'validation_error',
                            message: 'Validation failed for POST /messages',
                            errors: [{ message: 'chat_extra_data is larger than 8192 bytes' }],
                        },
                    })
            )
        );
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        type('hello');
        pressEnter();
        expect(notice()).toBe('chat_extra_data is larger than 8192 bytes');
    });

    it('shows the extra-data error only after leaving the field or trying to send', () => {
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        openExtraData();
        typeExtraData('[1]');
        expect(host().querySelector('.composer__extra-error')).toBeNull();
        expect(sendButton().disabled).toBe(true);

        host()
            .querySelector('.composer__extra-field app-json-editor')
            ?.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
        fixture.detectChanges();
        expect(host().querySelector('.composer__extra-error')?.getAttribute('role')).toBe('alert');
    });

    it('collapses and clears extra data when another conversation opens, and says how to clear the stored value', () => {
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        openExtraData();
        typeExtraData('{"plan": "pro"}');
        expect(host().querySelector('.composer__extra-hint')?.textContent?.trim()).toBe(
            'Leave empty to keep the last value; send {} to clear.'
        );

        setInputs({ conversation: row({ id: 'c-2' }) });
        expect(fixture.componentInstance.isExtraDataOpen()).toBe(false);
        expect(fixture.componentInstance.extraData().value).toBeNull();
        expect(host().querySelector('app-json-editor')).toBeNull();
    });

    it('edits extra data in the shared JSON editor, which starts empty, not as {}', () => {
        setInputs({ conversation: row(), visitorToken: 'vt-1' });
        openExtraData();
        const editor = fixture.debugElement.query(By.directive(JsonEditorComponent))
            .componentInstance as JsonEditorComponent;
        expect(editor.jsonData).toBe('');
        expect(editor.allowEmpty()).toBe(true);
        expect(editor.editorOptions.ariaLabel).toBe('Extra data (JSON) sent with every visitor message');
        expect(editor.resizable).toBe(false);

        // Collapsing keeps what was typed: it is still sent, and shown again on reopening.
        typeExtraData('{"plan": "pro"}');
        openExtraData();
        expect(host().querySelector('app-json-editor')).toBeNull();
        openExtraData();
        expect(
            (fixture.debugElement.query(By.directive(JsonEditorComponent)).componentInstance as JsonEditorComponent)
                .jsonData
        ).toBe('{"plan": "pro"}');
    });

    it('offers Take over in place of the field on a real conversation the operator does not hold, saying why', () => {
        const claimRequested = vi.fn();
        fixture.componentInstance.claimRequested.subscribe(claimRequested);
        setInputs({
            conversation: row({
                is_test: false,
                mode: 'awaiting_human',
                visitor_number: 22,
                visitor_waiting_since: '2026-11-11T10:00:00Z',
            }),
        });
        expect(host().querySelector('textarea')).toBeNull();
        expect(takeOverNote()).toBe('Visitor 22 is waiting for a person. Take over to reply.');
        expect(takeOverButton()?.textContent?.trim()).toBe('Take over');
        takeOverButton()?.click();
        expect(claimRequested).toHaveBeenCalledTimes(1);

        setInputs({ conversation: row({ is_test: false, mode: 'bot', visitor_number: 22 }) });
        expect(takeOverNote()).toBe('Visitor 22 is talking to the bot. Take over to reply.');

        setInputs({
            conversation: row({ is_test: false, mode: 'human', assigned_operator_id: 7, visitor_number: 22 }),
        });
        expect(takeOverNote()).toBe('Visitor 22 is with another operator. Take over to reply.');

        setInputs({ isActionPending: true });
        expect(takeOverButton()?.disabled).toBe(true);

        setInputs({
            conversation: row({ is_test: false, mode: 'human', assigned_operator_id: 3 }),
            isClaimedByMe: true,
            isActionPending: false,
        });
        expect(takeOverButton()).toBeNull();
        expect(sendButton().getAttribute('aria-label')).toBe('Send');
        expect(input().disabled).toBe(false);
        expect(input().placeholder).toBe('Type a message…');
    });

    it('reports a run in progress on a real conversation, for the thread to say Bot is replying...', () => {
        setInputs({ conversation: row({ is_test: false, state: 'processing' }) });
        expect(fixture.componentInstance.isProcessing()).toBe(true);
    });

    it('has no switch on a real conversation, and Visitor is unavailable while a test has no token', () => {
        setInputs({ conversation: row({ is_test: false }) });
        expect(roleButtons()).toEqual([]);
        expect(takeOverButton()).not.toBeNull();

        setInputs({ conversation: row({ id: 'c-2' }), visitorToken: undefined });
        expect(roleButtons()[0].disabled).toBe(true);
        expect(fixture.componentInstance.role()).toBe('operator');
    });

    describe('on a conversation closed meanwhile', () => {
        const closedRefusal = () =>
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: {
                            code: 'conversation_closed',
                            message: 'Conversation is closed',
                            close_reason: 'ended',
                        },
                    })
            );

        it('has the conversation fetched again when the reply is refused, so the thread turns read-only', () => {
            chatApi.reply.mockReturnValueOnce(closedRefusal());
            setInputs({ conversation: row({ is_test: false, mode: 'human' }), isClaimedByMe: true });
            type('hi');
            pressEnter();
            expect(TestBed.inject(ToastService).error).toHaveBeenCalledWith('Conversation is closed');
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
