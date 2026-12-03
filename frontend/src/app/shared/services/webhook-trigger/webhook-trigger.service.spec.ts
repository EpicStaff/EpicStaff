import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { BinnedWebhookTrigger, WebhookTriggerDraft, WebhookTriggerModel } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { WebhookTriggerService } from './webhook-trigger.service';

// A trigger as the edit form writes it back with its Online switch untouched: as loaded, read-only fields included,
// without `is_enabled`.
const LOADED_DRAFT: WebhookTriggerDraft = {
    id: 5,
    path: 'orders',
    provider_type: 'direct',
    ngrok_config: null,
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

const READ_ONLY_KEYS = [
    'id',
    'live_url',
    'public_id',
    'legacy_url',
    'legacy_path_route',
    'auth',
    'created_by',
    'created_at',
    'last_edited_by',
    'last_edited_at',
];

describe('WebhookTriggerService payloads', () => {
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

    it('sends only the path and provider when a loaded direct trigger is updated as-is', () => {
        service.update(5, LOADED_DRAFT).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ path: 'orders', provider_type: 'direct' });
        for (const key of READ_ONLY_KEYS) {
            expect(request.request.body).not.toHaveProperty(key);
        }
        request.flush(LOADED_TRIGGER);
    });

    it('sends none of the read-only fields when a loaded trigger is posted as a new one', () => {
        service.create({ ...LOADED_DRAFT, id: undefined, path: 'orders-copy' }).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/');
        expect(request.request.method).toBe('POST');
        for (const key of READ_ONLY_KEYS) {
            expect(request.request.body).not.toHaveProperty(key);
        }
        request.flush({ ...LOADED_TRIGGER, id: 6, path: 'orders-copy', legacy_url: null });
    });

    it('creates a direct trigger without ngrok_config, which the backend refuses for it', () => {
        service
            .create({ path: 'orders', provider_type: 'direct', ngrok_config: null, auth_kind: 'webhook' })
            .subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/');
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toEqual({ path: 'orders', provider_type: 'direct', auth_kind: 'webhook' });
        request.flush(LOADED_TRIGGER);
    });

    it('leaves out an ngrok_config left over on a trigger switched from ngrok to direct', () => {
        service
            .update(5, {
                ...LOADED_DRAFT,
                ngrok_config: { name: 'Old tunnel', auth_token_secret_id: 9, domain: null, region: 'eu' },
            })
            .subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.body).not.toHaveProperty('ngrok_config');
        request.flush(LOADED_TRIGGER);
    });

    it('sends the ngrok_config of an ngrok trigger, and the auth keys only when the caller set them', () => {
        service
            .create({
                path: 'telegram-bot',
                provider_type: 'ngrok',
                ngrok_config: { name: 'Bot tunnel', auth_token_secret_id: 9, domain: null, region: 'eu' },
                auth_kind: 'telegram',
                auth_secret_id: 12,
            })
            .subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/');
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toEqual({
            path: 'telegram-bot',
            provider_type: 'ngrok',
            ngrok_config: { name: 'Bot tunnel', auth_token_secret_id: 9, domain: null, region: 'eu' },
            auth_kind: 'telegram',
            auth_secret_id: 12,
        });
        request.flush({ ...LOADED_TRIGGER, id: 6, path: 'telegram-bot' });
    });

    it('creates a trigger with its allowed senders', () => {
        service
            .create({
                path: 'orders',
                provider_type: 'direct',
                ngrok_config: null,
                source_mode: 'list',
                allowed_source_cidrs: ['203.0.113.7', '10.0.0.0/8', 'preset:telegram'],
            })
            .subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/');
        expect(request.request.body).toEqual({
            path: 'orders',
            provider_type: 'direct',
            source_mode: 'list',
            allowed_source_cidrs: ['203.0.113.7', '10.0.0.0/8', 'preset:telegram'],
        });
        request.flush(LOADED_TRIGGER);
    });

    it('sends the allowed senders of a list trigger on update, read-only fields still left out', () => {
        service
            .update(5, { ...LOADED_DRAFT, source_mode: 'list', allowed_source_cidrs: ['203.0.113.7/32'] })
            .subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.body).toEqual({
            path: 'orders',
            provider_type: 'direct',
            source_mode: 'list',
            allowed_source_cidrs: ['203.0.113.7/32'],
        });
        request.flush(LOADED_TRIGGER);
    });

    it('sends Any sender with an empty list, even if entries were left over', () => {
        service.update(5, { ...LOADED_DRAFT, source_mode: 'any', allowed_source_cidrs: ['10.0.0.0/8'] }).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.body).toMatchObject({ source_mode: 'any', allowed_source_cidrs: [] });
        request.flush(LOADED_TRIGGER);
    });

    // The app cannot tell what another mode allows, so it never writes over one: the backend keeps what it has.
    it.each<[string, unknown]>([
        ['no mode', undefined],
        ['an unrecognised mode', 'unrecognised-mode'],
        ['an empty mode', ''],
    ])('sends neither sender field for %s', (_case, storedMode) => {
        const loaded = { ...LOADED_DRAFT, source_mode: storedMode, allowed_source_cidrs: ['10.0.0.0/8'] };
        service.update(5, loaded as WebhookTriggerDraft).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.body).not.toHaveProperty('source_mode');
        expect(request.request.body).not.toHaveProperty('allowed_source_cidrs');
        request.flush(LOADED_TRIGGER);
    });

    it.each<[string, boolean, (trigger: WebhookTriggerDraft) => void]>([
        ['create', false, (trigger) => service.create(trigger).subscribe()],
        ['create', true, (trigger) => service.create(trigger).subscribe()],
        ['update', false, (trigger) => service.update(5, trigger).subscribe()],
        ['update', true, (trigger) => service.update(5, trigger).subscribe()],
    ])('sends is_enabled on %s when the draft has it (is_enabled: %s)', (_method, isEnabled, save) => {
        save({ ...LOADED_DRAFT, is_enabled: isEnabled });

        const request = httpMock.expectOne(() => true);
        expect(request.request.body).toHaveProperty('is_enabled', isEnabled);
        request.flush(LOADED_TRIGGER);
    });

    // A draft without a chosen state leaves the stored one as it is (a new trigger starts online).
    it.each<[string, (trigger: WebhookTriggerDraft) => void]>([
        ['create', (trigger) => service.create(trigger).subscribe()],
        ['update', (trigger) => service.update(5, trigger).subscribe()],
    ])('leaves is_enabled out on %s when the draft has none', (_method, save) => {
        save(LOADED_DRAFT);

        const request = httpMock.expectOne(() => true);
        expect(request.request.body).not.toHaveProperty('is_enabled');
        request.flush(LOADED_TRIGGER);
    });

    it('leaves auth_kind out when only the secret changed', () => {
        service.update(5, { ...LOADED_DRAFT, auth_secret_id: 12 }).subscribe();

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.body).toHaveProperty('auth_secret_id', 12);
        expect(request.request.body).not.toHaveProperty('auth_kind');
        request.flush(LOADED_TRIGGER);
    });
});

describe('WebhookTriggerService stopLegacyUrl', () => {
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

    it('POSTs to the stop-legacy-url action with no body and returns the trigger without its old URL', () => {
        let result: WebhookTriggerModel | undefined;
        service.stopLegacyUrl(5).subscribe((trigger) => (result = trigger));

        const request = httpMock.expectOne('/api/webhook-triggers/5/stop-legacy-url/');
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toBeNull();
        request.flush({ ...LOADED_TRIGGER, legacy_url: null, legacy_path_route: false });

        expect(result?.legacy_url).toBeNull();
    });

    it('tells the trigger lists to reload once the old URL is stopped, and not when stopping fails', () => {
        let notices = 0;
        service.changed$.subscribe(() => notices++);

        service.stopLegacyUrl(5).subscribe({ error: () => undefined });
        httpMock.expectOne('/api/webhook-triggers/5/stop-legacy-url/').flush(
            {
                type: 'client_error',
                errors: [{ code: 'not_found', detail: 'Not found.', attr: null, context: null }],
            },
            { status: 404, statusText: 'Not Found' }
        );
        expect(notices).toBe(0);

        service.stopLegacyUrl(5).subscribe();
        httpMock
            .expectOne('/api/webhook-triggers/5/stop-legacy-url/')
            .flush({ ...LOADED_TRIGGER, legacy_url: null, legacy_path_route: false });
        expect(notices).toBe(1);
    });
});

describe('WebhookTriggerService setEnabled', () => {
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

    it.each([false, true])('PATCHes only is_enabled: %s and returns the trigger as the backend has it', (isEnabled) => {
        let result: WebhookTriggerModel | undefined;
        service.setEnabled(5, isEnabled).subscribe((trigger) => (result = trigger));

        const request = httpMock.expectOne('/api/webhook-triggers/5/');
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ is_enabled: isEnabled });
        request.flush({ ...LOADED_TRIGGER, is_enabled: isEnabled });

        expect(result?.is_enabled).toBe(isEnabled);
    });

    it('tells the trigger lists to reload once switched, and not when the switch is refused', () => {
        let notices = 0;
        service.changed$.subscribe(() => notices++);

        service.setEnabled(5, false).subscribe({ error: () => undefined });
        httpMock.expectOne('/api/webhook-triggers/5/').flush(
            {
                type: 'client_error',
                errors: [{ code: 'permission_denied', detail: 'Forbidden.', attr: null, context: null }],
            },
            { status: 403, statusText: 'Forbidden' }
        );
        expect(notices).toBe(0);

        service.setEnabled(5, false).subscribe();
        httpMock.expectOne('/api/webhook-triggers/5/').flush({ ...LOADED_TRIGGER, is_enabled: false });
        expect(notices).toBe(1);
    });
});

describe('WebhookTriggerService recycle bin', () => {
    const BIN = '/api/webhook-triggers/recycle-bin/';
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

    function binEntry(id: number) {
        return { id, name: `hook-${id}`, deleted_at: '2026-10-01T10:00:00Z', days_left: 5 };
    }

    it('reads every page of the paged bin and keeps only the id and name', () => {
        let result: BinnedWebhookTrigger[] | undefined;
        service.listInRecycleBin().subscribe((triggers) => (result = triggers));

        const first = Array.from({ length: 100 }, (_, index) => binEntry(index + 1));
        httpMock
            .expectOne(`${BIN}?limit=100&offset=0`)
            .flush({ count: 101, next: null, previous: null, results: first });
        httpMock
            .expectOne(`${BIN}?limit=100&offset=100`)
            .flush({ count: 101, next: null, previous: null, results: [binEntry(101)] });

        expect(result).toHaveLength(101);
        expect(result?.at(-1)).toEqual({ id: 101, name: 'hook-101' });
    });

    it('returns an empty list for an empty bin', () => {
        let result: BinnedWebhookTrigger[] | undefined;
        service.listInRecycleBin().subscribe((triggers) => (result = triggers));

        httpMock.expectOne(`${BIN}?limit=100&offset=0`).flush({ count: 0, next: null, previous: null, results: [] });

        expect(result).toEqual([]);
    });
});
