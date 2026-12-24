import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { Observable, of } from 'rxjs';

import { PhoneLayoutService } from '../../../core/services/phone-layout.service';
import { ActiveOrgService } from '../../../services/auth/active-org.service';
import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import { CHAT_BINDING_DEFAULTS, ChatBinding } from '../models/chat.model';
import { ChatBindingActionsService } from './chat-binding-actions.service';

const binding: ChatBinding = {
    ...CHAT_BINDING_DEFAULTS,
    response_time_seconds: 600,
    on_response_timeout: 'handback',
    handback_message: 'Back to the bot.',
    close_after_seconds: 86_400,
    id: 'b-1',
    org_id: 1,
    graph_id: 5,
    name: 'Q&A',
    bot_display_name: 'Q&A',
    public_key: 'pk',
    is_active: true,
    token_budget_per_conversation: 1000,
    daily_token_budget: 1_000_000,
    broken_reason: null,
    contract_errors: [],
    created_at: '',
    updated_at: '',
    delivery_url: '',
    messages_endpoint: 'http://localhost/chat/server/v1/bindings/b-1/messages',
    bot_api_enabled: false,
    bot_source_mode: 'any',
    bot_allowed_source_cidrs: [],
    delivery_failing_since: null,
    delivery_last_error: '',
    telegram: null,
};

const bindingsUrl = '/chat/operator/v1/bindings';

describe('ChatBindingActionsService', () => {
    let service: ChatBindingActionsService;
    let httpMock: HttpTestingController;
    const confirmation = { confirm: vi.fn(), confirmDelete: vi.fn() };
    const toast = { error: vi.fn(), success: vi.fn() };
    const dialog = { open: vi.fn() };
    const isPhone = signal(false);
    const router = { navigate: vi.fn(() => Promise.resolve(true)) };

    function collect<T>(source: Observable<T>): T[] {
        const values: T[] = [];
        source.subscribe((value) => values.push(value));
        return values;
    }

    const failWith = (url: string, method: string, body: object, status: number): void =>
        httpMock.expectOne({ method, url }).flush(body, { status, statusText: 'Error' });

    beforeEach(() => {
        vi.clearAllMocks();
        isPhone.set(false);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { chatApiUrl: '/chat/' } as unknown as ConfigService },
                { provide: ConfirmationDialogService, useValue: confirmation },
                { provide: ToastService, useValue: toast },
                { provide: Dialog, useValue: dialog },
                { provide: PhoneLayoutService, useValue: { isPhone } },
                { provide: Router, useValue: router },
            ],
        });
        TestBed.inject(ActiveOrgService).set(1);
        service = TestBed.inject(ChatBindingActionsService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        httpMock.verify();
        localStorage.clear();
    });

    it('creates a desk in the dialog, opens a created one, and reloads the desks on every close', () => {
        dialog.open.mockReturnValueOnce({ closed: of(binding) }).mockReturnValueOnce({ closed: of(undefined) });

        expect(collect(service.create())).toEqual([binding]);
        expect(router.navigate).toHaveBeenCalledWith(['/chat-bindings', 'b-1']);
        httpMock.expectOne({ method: 'GET', url: bindingsUrl }).flush([binding]);

        // Escape after a create that showed a secret closes without a result: the desks still reload.
        expect(collect(service.create())).toEqual([null]);
        expect(router.navigate).toHaveBeenCalledTimes(1);
        httpMock.expectOne({ method: 'GET', url: bindingsUrl }).flush([binding]);
    });

    it('escapes the desk name in the pause confirmation, which is HTML', () => {
        confirmation.confirm.mockReturnValueOnce(of(false));
        collect(service.pause(binding));
        expect(confirmation.confirm).toHaveBeenCalledWith(
            expect.objectContaining({ message: expect.stringContaining('<strong>Q&amp;A</strong>') })
        );
    });

    it.each([
        { action: 'pause', confirm: 'confirm', url: `${bindingsUrl}/b-1/pause`, method: 'POST' },
        { action: 'delete', confirm: 'confirmDelete', url: `${bindingsUrl}/b-1`, method: 'DELETE' },
    ] as const)(
        'reports no change when a confirmed $action fails, and toasts it',
        ({ action, confirm, url, method }) => {
            confirmation[confirm].mockReturnValueOnce(of(true));
            const values = collect(service[action](binding));
            failWith(
                url,
                method,
                {
                    type: 'server_error',
                    errors: [{ code: 'internal_error', detail: 'Refused.', attr: null, context: null }],
                },
                500
            );
            expect(values).toEqual([]);
            expect(toast.error).toHaveBeenCalled();
        }
    );

    it('resumes without asking and reports the change', () => {
        const values = collect(service.resume(binding));
        httpMock.expectOne({ method: 'POST', url: `${bindingsUrl}/b-1/resume` }).flush(binding);
        expect(values).toEqual([true]);
        expect(confirmation.confirm).not.toHaveBeenCalled();
    });

    // A contract refusal stored the fresh errors on the desk, so the caller must reload it.
    it.each([
        { code: 'contract_failed', status: 400, reportsChange: true },
        { code: 'unknown_flow', status: 400, reportsChange: true },
        { code: 'internal_error', status: 500, reportsChange: false },
    ])('toasts a $code resume refusal, reporting a change: $reportsChange', ({ code, status, reportsChange }) => {
        const values = collect(service.resume(binding));
        failWith(
            `${bindingsUrl}/b-1/resume`,
            'POST',
            { type: 'client_error', errors: [{ code, detail: 'Resume refused.', attr: null, context: null }] },
            status
        );
        expect(values).toEqual(reportsChange ? [true] : []);
        expect(toast.error).toHaveBeenCalled();
    });

    it('pauses a desk only once confirmed', () => {
        confirmation.confirm.mockReturnValueOnce(of(false));
        expect(collect(service.pause(binding))).toEqual([]);
        httpMock.expectNone(`${bindingsUrl}/b-1/pause`);

        confirmation.confirm.mockReturnValueOnce(of(true));
        const values = collect(service.pause(binding));
        httpMock.expectOne({ method: 'POST', url: `${bindingsUrl}/b-1/pause` }).flush({ ...binding, is_active: false });
        expect(values).toEqual([true]);
    });

    it('deletes a desk only once confirmed', () => {
        confirmation.confirmDelete.mockReturnValueOnce(of(false));
        expect(collect(service.delete(binding))).toEqual([]);
        httpMock.expectNone(`${bindingsUrl}/b-1`);

        confirmation.confirmDelete.mockReturnValueOnce(of(true));
        const values = collect(service.delete(binding));
        httpMock.expectOne({ method: 'DELETE', url: `${bindingsUrl}/b-1` }).flush(null);
        expect(values).toEqual([true]);
    });
});
