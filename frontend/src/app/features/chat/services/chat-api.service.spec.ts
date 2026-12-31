import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { wasHandledByForbiddenInterceptor } from '../../../core/interceptors/forbidden-interceptor-handled.util';
import { SKIP_AUTH_HEADER_OVERRIDE } from '../../../core/interceptors/skip-auth-header-override.context';
import { SKIP_FORBIDDEN_RELOAD } from '../../../core/interceptors/skip-forbidden-reload.context';
import { ConfigService } from '../../../services/config';
import { ChatBinding, ChatTelegramConnectInput } from '../models/chat.model';
import { ChatApiService, ConversationListParams } from './chat-api.service';

const CONNECT_INPUT: ChatTelegramConnectInput = { secret_id: 7, replace_webhook: true };

describe('ChatApiService', () => {
    let service: ChatApiService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { chatApiUrl: '/chat/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(ChatApiService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    const listCases: { name: string; params: ConversationListParams; expected: Record<string, string> }[] = [
        {
            name: 'a desk and a cursor',
            params: { section: 'waiting', binding: 'b-1', cursor: 'opaque-2' },
            expected: { section: 'waiting', cursor: 'opaque-2', binding: 'b-1' },
        },
        {
            name: 'nothing but the section, a blank search not sent',
            params: { section: 'bot', binding: null, mine: false, q: '   ' },
            expected: { section: 'bot' },
        },
        {
            name: 'Mine, the order and a trimmed search, no desk',
            params: { section: 'in_progress', binding: null, mine: true, order: 'oldest', q: '  #12 ' },
            expected: { section: 'in_progress', mine: 'true', order: 'oldest', q: '#12' },
        },
    ];

    it.each(listCases)('lists conversations with only the filters set: $name', ({ params, expected }) => {
        service.getConversations(params).subscribe();
        const request = httpMock.expectOne((candidate) => candidate.url === '/chat/operator/v1/conversations');
        const sent = request.request.params;
        expect(Object.fromEntries(sent.keys().map((key) => [key, sent.get(key)]))).toEqual(expected);
        request.flush({ results: [], next_cursor: null });
    });

    it('sends a visitor message with the visitor token, past the auth and forbidden interceptors, and only the extras set', () => {
        const url = '/chat/public/v1/conversations/c-1/messages';
        service.sendAsVisitor('c-1', 'visitor-token', 'hello').subscribe();
        const plain = httpMock.expectOne({ method: 'POST', url }).request;
        expect(plain.body).toEqual({ content: 'hello' });
        expect(plain.headers.get('Authorization')).toBe('Bearer visitor-token');
        expect(plain.context.get(SKIP_AUTH_HEADER_OVERRIDE)).toBe(true);
        expect(plain.context.get(SKIP_FORBIDDEN_RELOAD)).toBe(true);

        service
            .sendAsVisitor('c-1', 'visitor-token', 'Yes', {
                action: { type: 'button', id: 'yes' },
                chat_extra_data: { plan: 'pro' },
            })
            .subscribe();
        expect(httpMock.expectOne({ method: 'POST', url }).request.body).toEqual({
            content: 'Yes',
            action: { type: 'button', id: 'yes' },
            chat_extra_data: { plan: 'pro' },
        });
    });

    it('sends the inbox stream calls, made on every page, with the user JWT but without the forbidden reload', () => {
        service.getInboxTicket().subscribe();
        service.getInboxBadges().subscribe();
        for (const url of ['/chat/operator/v1/inbox/stream-ticket', '/chat/operator/v1/inbox/badges']) {
            const request = httpMock.expectOne(url);
            expect(request.request.context.get(SKIP_FORBIDDEN_RELOAD)).toBe(true);
            expect(request.request.context.get(SKIP_AUTH_HEADER_OVERRIDE)).toBe(false);
            request.flush({});
        }
    });

    it.each(['claim', 'close'] as const)('posts the force flag on a %s only when asked', (action) => {
        const url = `/chat/operator/v1/conversations/c-1/${action}`;
        service[action]('c-1').subscribe();
        expect(httpMock.expectOne({ method: 'POST', url }).request.body).toEqual({ force: false });
        service[action]('c-1', true).subscribe();
        expect(httpMock.expectOne({ method: 'POST', url }).request.body).toEqual({ force: true });
    });

    it("creates or replaces a desk's bot key, answering the key, and removes it", () => {
        const url = '/chat/operator/v1/bindings/b-1/bot-key';
        let created: { bot_key: string } | undefined;
        service.createBotKey('b-1').subscribe((answer) => (created = answer));
        httpMock.expectOne({ method: 'POST', url }).flush({ bot_key: 'cbk_once' });
        expect(created).toEqual({ bot_key: 'cbk_once' });

        let removed = false;
        service.deleteBotKey('b-1').subscribe(() => (removed = true));
        httpMock.expectOne({ method: 'DELETE', url }).flush(null, { status: 204, statusText: 'No Content' });
        expect(removed).toBe(true);
    });

    it('connects a desk to Telegram with the secret and the replace flag, answering the desk, and disconnects it', () => {
        const url = '/chat/operator/v1/bindings/b-1/telegram';
        const telegram = {
            bot_username: 'desk_bot',
            webhook_url: 'https://chat.example.com/chat/telegram/v1/bindings/b-1/updates',
            connected_at: '2026-12-22T10:00:00+00:00',
        };
        let connected: ChatBinding | undefined;
        service.connectTelegram('b-1', CONNECT_INPUT).subscribe((answer) => (connected = answer));
        const request = httpMock.expectOne({ method: 'POST', url });
        expect(request.request.body).toEqual({ secret_id: 7, replace_webhook: true });
        request.flush({ id: 'b-1', telegram });
        expect(connected?.telegram).toEqual(telegram);

        let disconnected = false;
        service.disconnectTelegram('b-1').subscribe(() => (disconnected = true));
        httpMock.expectOne({ method: 'DELETE', url }).flush(null, { status: 204, statusText: 'No Content' });
        expect(disconnected).toBe(true);
    });

    // Otherwise the page is entered again: the settings close and the refusal under the field is never seen.
    it('leaves a connect refused for the missing Use on Secrets to the settings, without a session refresh', () => {
        let refusal: unknown;
        service.connectTelegram('b-1', CONNECT_INPUT).subscribe({ error: (error: unknown) => (refusal = error) });

        const request = httpMock.expectOne({ method: 'POST', url: '/chat/operator/v1/bindings/b-1/telegram' });
        request.flush(
            {
                type: 'client_error',
                errors: [{ code: 'secret_use_forbidden', detail: 'Forbidden.', attr: 'secret_id', context: null }],
            },
            { status: 403, statusText: 'Forbidden' }
        );

        expect(refusal).toBeInstanceOf(HttpErrorResponse);
        expect(wasHandledByForbiddenInterceptor(refusal, request.request.context)).toBe(false);
    });

    it("reads where the desk's bot sends its updates, and points them at the desk again, answering the desk", () => {
        const url = '/chat/operator/v1/bindings/b-1/telegram/webhook';
        const status = {
            url: 'https://other.example.com/hook',
            points_here: false,
            pending_update_count: 3,
            last_error_message: null,
            last_error_at: null,
        };
        let read: unknown;
        service.getTelegramWebhook('b-1').subscribe((answer) => (read = answer));
        httpMock.expectOne({ method: 'GET', url }).flush(status);
        expect(read).toEqual(status);

        let reconnected: ChatBinding | undefined;
        service.reconnectTelegramWebhook('b-1').subscribe((answer) => (reconnected = answer));
        const request = httpMock.expectOne({ method: 'POST', url });
        expect(request.request.body).toEqual({});
        request.flush({ id: 'b-1', telegram: null });
        expect(reconnected?.id).toBe('b-1');
    });
});
