import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { WebhookTriggerDraft, WebhookTriggerModel } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { WebhookTriggerService } from './webhook-trigger.service';

// A trigger as the edit form writes it back with its Online switch untouched: as loaded, read-only fields included,
// without `is_enabled`.
const LOADED_DRAFT: WebhookTriggerDraft = {
    id: 5,
    path: 'orders',
    live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/orders',
    public_id: '0123456789abcdef0123456789abcdef',
    legacy_url: 'https://epicstaff.example.com/webhooks/orders',
    legacy_path_route: true,
    auth: { kind: 'webhook', secret_tail: '…a1b2', secret_id: null },
    created_by: { id: 2, display_name: 'Grace Hopper', avatar_url: null },
    created_at: '2026-09-15T08:00:00Z',
    last_edited_by: { id: 3, display_name: 'Ada Lovelace', avatar_url: 'https://example.com/avatars/3.png' },
    last_edited_at: '2026-10-01T09:30:00Z',
};

// A trigger exactly as `GET /webhook-triggers/{id}/` returns it.
const LOADED_TRIGGER: WebhookTriggerModel = { ...LOADED_DRAFT, is_enabled: true };

describe('WebhookTriggerService', () => {
    let service: WebhookTriggerService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(WebhookTriggerService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    // Read-only fields never go back; auth keys and is_enabled only when set; senders only for a mode the app writes,
    // so a save can never overwrite (or widen) a mode the app does not know.
    it.each<[string, Record<string, unknown>, Record<string, unknown>]>([
        ['a loaded trigger saved as-is', {}, { path: 'orders' }],
        [
            'a list trigger with a new secret, switched offline',
            { source_mode: 'list', allowed_source_cidrs: ['203.0.113.7/32'], auth_secret_id: 12, is_enabled: false },
            {
                path: 'orders',
                source_mode: 'list',
                allowed_source_cidrs: ['203.0.113.7/32'],
                auth_secret_id: 12,
                is_enabled: false,
            },
        ],
        [
            'a trigger with an unrecognised sender mode',
            { source_mode: 'unrecognised-mode', allowed_source_cidrs: ['10.0.0.0/8'] },
            { path: 'orders' },
        ],
        [
            'an Any-sender trigger with leftover entries',
            { source_mode: 'any', allowed_source_cidrs: ['10.0.0.0/8'] },
            { path: 'orders', source_mode: 'any', allowed_source_cidrs: [] },
        ],
    ])('PATCHes only the writable fields for %s', (_case, changes, expectedBody) => {
        service.update(5, { ...LOADED_DRAFT, ...changes } as unknown as WebhookTriggerDraft).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual(expectedBody);
        request.flush(LOADED_TRIGGER);
    });

    it('creates a trigger from its path and the auth keys the caller set, and nothing else', () => {
        service.create({ path: 'telegram-bot', auth_kind: 'telegram', auth_secret_id: 12 }).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/');
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toEqual({ path: 'telegram-bot', auth_kind: 'telegram', auth_secret_id: 12 });
        request.flush({ ...LOADED_TRIGGER, id: 6, path: 'telegram-bot' });
    });

    it('switches a trigger offline by PATCHing only is_enabled', () => {
        service.setEnabled(5, false).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ is_enabled: false });
        request.flush({ ...LOADED_TRIGGER, is_enabled: false });
    });

    it('stops the old URL by POSTing to the stop-legacy-url action with no body', () => {
        service.stopLegacyUrl(5).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/stop-legacy-url/');
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toBeNull();
        request.flush({ ...LOADED_TRIGGER, legacy_url: null, legacy_path_route: false });
    });

    it.each<[string, () => void, string, WebhookTriggerModel]>([
        [
            'switched offline',
            () => service.setEnabled(5, false).subscribe({ error: () => undefined }),
            '/api/webhook-triggers/5/',
            { ...LOADED_TRIGGER, is_enabled: false },
        ],
        [
            'its old URL is stopped',
            () => service.stopLegacyUrl(5).subscribe({ error: () => undefined }),
            '/api/webhook-triggers/5/stop-legacy-url/',
            { ...LOADED_TRIGGER, legacy_url: null, legacy_path_route: false },
        ],
    ])('tells the trigger lists to reload once %s, and not when that fails', (_case, act, url, saved) => {
        let notices = 0;
        service.changed$.subscribe(() => notices++);

        act();
        httpMock.expectOne(url).flush(
            {
                type: 'client_error',
                errors: [{ code: 'permission_denied', detail: 'Forbidden.', attr: null, context: null }],
            },
            { status: 403, statusText: 'Forbidden' }
        );
        expect(notices).toBe(0);

        act();
        httpMock.expectOne(url).flush(saved);
        expect(notices).toBe(1);
    });
});
