import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { APP_STORAGE } from '@shared/services';
import { Subject } from 'rxjs';

import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { ToastService } from '../../../services/notifications';
import { provideChatStorages } from '../chat.providers';
import { CHAT_BINDING_DEFAULTS, ChatBinding } from '../models/chat.model';
import { ChatApiService } from './chat-api.service';
import { ChatDesksStorageService } from './chat-desks-storage.service';

const desk = (id: string, name: string): ChatBinding => ({
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    id,
    org_id: 1,
    graph_id: 5,
    name,
    bot_display_name: name,
    public_key: 'pk',
    is_active: true,
    token_budget_per_conversation: 1000,
    daily_token_budget: 1_000_000,
    broken_reason: null,
    contract_errors: [],
    created_at: '',
    updated_at: '',
    delivery_url: '',
    messages_endpoint: `http://localhost/chat/server/v1/bindings/${id}/messages`,
    bot_api_enabled: false,
    bot_source_mode: 'any',
    bot_allowed_source_cidrs: [],
    delivery_failing_since: null,
    delivery_last_error: '',
    telegram: null,
});

describe('ChatDesksStorageService', () => {
    let storage: ChatDesksStorageService;
    let responses: Subject<ChatBinding[]>[];
    const chatApi = {
        getBindings: vi.fn(() => {
            const response = new Subject<ChatBinding[]>();
            responses.push(response);
            return response;
        }),
    };
    const toast = { error: vi.fn() };

    beforeEach(() => {
        vi.clearAllMocks();
        responses = [];
        TestBed.configureTestingModule({
            providers: [
                provideChatStorages(),
                { provide: ChatApiService, useValue: chatApi },
                { provide: ToastService, useValue: toast },
            ],
        });
        TestBed.inject(ActiveOrgService).set(1);
        storage = TestBed.inject(ChatDesksStorageService);
    });

    afterEach(() => localStorage.clear());

    it('lets only the latest request land when two answer out of order', () => {
        storage.reload();
        const latest = storage.reload();
        responses[1].next([desk('b-1', 'Support'), desk('b-2', 'Sales')]);
        responses[0].next([desk('b-1', 'Support')]);
        expect(storage.desks().map(({ id }) => id)).toEqual(['b-1', 'b-2']);
        expect(storage.landedRequest()).toBe(latest);
    });

    it('keeps the desks it has when a later reload fails', () => {
        storage.reload();
        responses[0].next([desk('b-1', 'Support')]);
        storage.reload();
        responses[1].error(new HttpErrorResponse({ status: 500, statusText: 'Server Error' }));
        expect(storage.desks().map(({ id }) => id)).toEqual(['b-1']);
        expect(storage.loadFailed()).toBe(false);
        expect(toast.error).toHaveBeenCalledTimes(1);
    });

    it("is cleared on org switch and logout: the old org's desks go, a request in flight never lands, and none goes out without an org", () => {
        expect(TestBed.inject(APP_STORAGE)).toContain(storage);
        const before = storage.reload();
        responses[0].next([desk('b-1', 'Support')]);
        storage.reload();

        storage.clear();
        responses[1].next([desk('b-1', 'Support')]);
        expect(storage.desks()).toEqual([]);
        expect(storage.isLoaded()).toBe(false);
        expect(storage.landedRequest()).toBe(0);
        expect(storage.isLoading()).toBe(false);
        // Request numbers keep growing, so one taken before the clear never matches a list loaded after it.
        expect(storage.reload()).toBeGreaterThan(before! + 1);

        storage.clear();
        TestBed.inject(ActiveOrgService).set(null);
        expect(storage.reload()).toBeNull();
        expect(chatApi.getBindings).toHaveBeenCalledTimes(3);
    });
});
