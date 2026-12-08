import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { of } from 'rxjs';

import { ProfileService } from '../../../services/auth/profile.service';
import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import { ChatConversation } from '../models/chat.model';
import { ChatConversationActionsService } from './chat-conversation-actions.service';

const conversation = (overrides: Partial<ChatConversation> = {}): ChatConversation => ({
    id: 'c-1',
    binding_id: 'b-1',
    mode: 'awaiting_human',
    state: 'idle',
    is_test: false,
    assigned_operator_id: null,
    tokens_used: 0,
    turns: 0,
    tokens_today: 0,
    turns_today: 0,
    last_message_at: '2026-10-10T10:00:00Z',
    last_message_preview: 'hello',
    handoff_reason: '',
    handoff_at: '2026-10-10T10:00:00Z',
    claimed_at: null,
    visitor_number: 1,
    chat_user_id: null,
    assigned_operator_name: null,
    last_message_role: 'user',
    last_message_author_user_id: null,
    last_message_author_name: null,
    visitor_waiting_since: '2026-10-10T10:00:00Z',
    status: 'open',
    close_reason: null,
    closed_at: null,
    closed_by_user_id: null,
    closed_by_name: null,
    ...overrides,
});

const closedRow = (): ChatConversation =>
    conversation({
        status: 'closed',
        close_reason: 'resolved',
        closed_at: '2026-10-10T11:00:00Z',
        closed_by_user_id: 3,
    });
const takenRow = (): ChatConversation => conversation({ mode: 'human', assigned_operator_id: 3 });

const conversationUrl = '/chat/operator/v1/conversations/c-1';

describe('ChatConversationActionsService', () => {
    let service: ChatConversationActionsService;
    let httpMock: HttpTestingController;
    let changed: ChatConversation[];
    const confirmation = { confirm: vi.fn() };
    const toast = { error: vi.fn() };

    /** The pending POST to one of the conversation's actions; fails the test when there is none. */
    const post = (action: 'claim' | 'release' | 'close'): TestRequest =>
        httpMock.expectOne({ method: 'POST', url: `${conversationUrl}/${action}` });
    const refuse = (request: TestRequest, code: string, status = 409): void =>
        request.flush(
            { type: 'client_error', errors: [{ code, detail: `Refused: ${code}`, attr: null, context: null }] },
            { status, statusText: 'Error' }
        );

    beforeEach(() => {
        vi.clearAllMocks();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { chatApiUrl: '/chat/' } as unknown as ConfigService },
                { provide: ConfirmationDialogService, useValue: confirmation },
                { provide: ToastService, useValue: toast },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: 3 }) } },
            ],
        });
        service = TestBed.inject(ChatConversationActionsService);
        httpMock = TestBed.inject(HttpTestingController);
        changed = [];
        service.changed$.subscribe((row) => changed.push(row));
    });

    afterEach(() => httpMock.verify());

    it('takes over with force off, asks before forcing over another hold, and publishes the row the server returned', () => {
        confirmation.confirm.mockReturnValueOnce(of(true));
        service.takeOver(conversation());
        const request = post('claim');
        expect(request.request.body).toEqual({ force: false });
        refuse(request, 'claimed_by_other');

        expect(confirmation.confirm).toHaveBeenCalledTimes(1);
        const forced = post('claim');
        expect(forced.request.body).toEqual({ force: true });
        forced.flush(takenRow());
        expect(changed).toEqual([takenRow()]);
        expect(service.isPending()).toBe(false);
    });

    it('sends nothing when the operator cancels a confirm', () => {
        confirmation.confirm.mockReturnValueOnce(of(false));
        service.takeOver(conversation());
        refuse(post('claim'), 'claimed_by_other');
        httpMock.expectNone(`${conversationUrl}/claim`);

        confirmation.confirm.mockReturnValueOnce(of(false));
        service.closeConversation(conversation());
        httpMock.expectNone(`${conversationUrl}/close`);
        expect(changed).toEqual([]);
        expect(service.isPending()).toBe(false);
    });

    it("closes another operator's conversation after one confirm, forcing it, and publishes the closed row", () => {
        confirmation.confirm.mockReturnValueOnce(of(true));
        service.closeConversation(conversation({ mode: 'human', assigned_operator_id: 7 }));
        expect(confirmation.confirm).toHaveBeenCalledTimes(1);
        const request = post('close');
        expect(request.request.body).toEqual({ force: true });
        request.flush(closedRow());
        expect(changed).toEqual([closedRow()]);
    });

    it.each([
        { name: 'releases', run: (row: ChatConversation) => service.release(row), action: 'release', body: {} },
        {
            name: 'resolves',
            run: (row: ChatConversation) => service.resolve(row),
            action: 'close',
            body: { force: false },
        },
    ] as const)('$name without asking and publishes the row the server returned', ({ run, action, body }) => {
        run(conversation());
        const request = post(action);
        expect(request.request.body).toEqual(body);
        expect(service.isPending()).toBe(true);

        request.flush(takenRow());
        expect(confirmation.confirm).not.toHaveBeenCalled();
        expect(changed).toEqual([takenRow()]);
        expect(service.isPending()).toBe(false);
    });

    it('asks before resolving a conversation another operator holds, then forces it', () => {
        confirmation.confirm.mockReturnValueOnce(of(true));
        service.resolve(conversation({ mode: 'human', assigned_operator_id: 7 }));
        refuse(post('close'), 'claimed_by_other');

        expect(confirmation.confirm).toHaveBeenCalledTimes(1);
        const forced = post('close');
        expect(forced.request.body).toEqual({ force: true });
        forced.flush(takenRow());
        expect(changed).toEqual([takenRow()]);
    });

    it('does not ask or fetch the conversation again on any other failure', () => {
        service.takeOver(conversation());
        refuse(post('claim'), 'internal_error', 500);

        expect(confirmation.confirm).not.toHaveBeenCalled();
        httpMock.expectNone(conversationUrl);
        expect(changed).toEqual([]);
        expect(service.isPending()).toBe(false);
    });

    it('fetches and publishes the conversation as it is when the server says it is closed', () => {
        service.release(conversation());
        refuse(post('release'), 'conversation_closed');

        httpMock.expectOne({ method: 'GET', url: conversationUrl }).flush(closedRow());
        expect(changed).toEqual([closedRow()]);
        expect(service.isPending()).toBe(false);
    });

    it('publishes nothing when fetching a conversation again fails', () => {
        service.refresh('c-1');
        httpMock.expectOne(conversationUrl).flush(null, { status: 500, statusText: 'Server Error' });
        expect(changed).toEqual([]);
    });

    it('closes an unheld conversation once confirmed, without forcing', () => {
        confirmation.confirm.mockReturnValueOnce(of(true));
        service.closeConversation(takenRow());
        const request = post('close');
        expect(request.request.body).toEqual({ force: false });
        request.flush(closedRow());
        expect(changed).toEqual([closedRow()]);
    });

    it('asks again before closing over a hold the row did not show, then forces it', () => {
        confirmation.confirm.mockReturnValueOnce(of(true)).mockReturnValueOnce(of(true));
        service.closeConversation(conversation());
        refuse(post('close'), 'claimed_by_other');

        expect(confirmation.confirm).toHaveBeenCalledTimes(2);
        const forced = post('close');
        expect(forced.request.body).toEqual({ force: true });
        forced.flush(closedRow());
        expect(changed).toEqual([closedRow()]);
    });

    it('runs one action at a time, wherever it was asked for', () => {
        service.takeOver(conversation());
        const pending = post('claim');
        expect(service.isPending()).toBe(true);

        service.release(conversation());
        service.takeOver(conversation({ id: 'c-2' }));
        httpMock.expectNone(`${conversationUrl}/release`);
        httpMock.expectNone('/chat/operator/v1/conversations/c-2/claim');

        pending.flush(takenRow());
        expect(service.isPending()).toBe(false);
    });
});
