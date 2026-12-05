import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { HttpInterceptorFn, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { WebhookTriggerModel } from '@shared/models';
import { Subject } from 'rxjs';

import { forbiddenInterceptor } from '../../../core/interceptors/forbidden.interceptor';
import { CurrentUserRefreshService } from '../../../services/auth/current-user-refresh.service';
import { ConfigService } from '../../../services/config';
import { ToastComponent } from '../../../services/notifications';
import { WebhookTriggerDialogComponent, WebhookTriggerDialogData } from './webhook-trigger-dialog.component';

const TRIGGER_URL = '/api/webhook-triggers/4/';
const BANNER_TEXT = "You can't edit it because you don't have the Use permission on flows.";

const TRIGGER: WebhookTriggerModel = {
    id: 4,
    path: 'orders',
    provider_type: 'ngrok',
    ngrok_config: { name: 'orders-tunnel', auth_token_secret_id: 5, domain: null, region: 'eu' },
    auth: { kind: 'telegram', secret_tail: 'eqwe', secret_id: 7 },
    is_enabled: true,
};

/** The 400 the backend sends when a write would change a secret reference and the caller lacks Secrets "Use". */
const SECRET_USE_REFUSAL = {
    status_code: 400,
    code: 'invalid',
    message:
        'ngrok_config: auth_token_secret_id: Changing the secrets referenced here requires the "Use" permission on ' +
        'Secrets. The existing selection was left unchanged. Ask an organization admin to grant it.',
};

const TWILIO_NEEDS_PUBLIC_HTTPS =
    "Twilio needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this server's https address, or use Ngrok.";

// jsdom has no ResizeObserver; the overflow directive behind <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface Setup {
    fixture: ComponentFixture<WebhookTriggerDialogComponent>;
    host: HTMLElement;
    httpMock: HttpTestingController;
    close: ReturnType<typeof vi.fn>;
    keydown: Subject<KeyboardEvent>;
}

/** Renders the dialog for a user without Secrets read: both secret lists answer 403. */
function render(data: WebhookTriggerDialogData, interceptors: HttpInterceptorFn[] = []): Setup {
    const close = vi.fn();
    const keydown = new Subject<KeyboardEvent>();
    TestBed.configureTestingModule({
        imports: [WebhookTriggerDialogComponent],
        providers: [
            provideHttpClient(withInterceptors(interceptors)),
            provideHttpClientTesting(),
            // Reached only for a 403 that may mean the role changed; the refusals tested here never get there.
            { provide: CurrentUserRefreshService, useValue: {} },
            { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            { provide: DialogRef, useValue: { close, keydownEvents: keydown } },
            { provide: DIALOG_DATA, useValue: data },
        ],
    });
    const httpMock = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(WebhookTriggerDialogComponent);
    fixture.detectChanges();
    for (const request of httpMock.match((req) => req.url.includes('/secrets/'))) {
        request.flush({ detail: 'forbidden' }, { status: 403, statusText: 'Forbidden' });
    }
    fixture.detectChanges();
    return { fixture, host: fixture.nativeElement as HTMLElement, httpMock, close, keydown };
}

function buttons(host: HTMLElement): string[] {
    return Array.from(host.querySelectorAll('.dialog__actions app-button'), (button) =>
        (button.textContent ?? '').trim()
    );
}

function clickButton(host: HTMLElement, label: string): void {
    const button = Array.from(host.querySelectorAll<HTMLElement>('.dialog__actions app-button')).find(
        (element) => (element.textContent ?? '').trim() === label
    );
    button!.querySelector('button')!.click();
}

function text(host: HTMLElement, selector: string): string {
    return (host.querySelector(selector)?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function typeInto(setup: Setup, controlName: string, value: string): void {
    const input = setup.host.querySelector<HTMLInputElement>(`[formcontrolname="${controlName}"] input`)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    setup.fixture.detectChanges();
}

function pick(setup: Setup, controlName: string, name: string): void {
    setup.host.querySelector<HTMLButtonElement>(`app-select[formcontrolname="${controlName}"] .selector__btn`)!.click();
    setup.fixture.detectChanges();
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    const option = Array.from(overlay.querySelectorAll<HTMLButtonElement>('.selector__option')).find(
        (candidate) => candidate.querySelector('.selector__text')?.textContent?.trim() === name
    );
    option!.click();
    setup.fixture.detectChanges();
}

function pressEnter(keydown: Subject<KeyboardEvent>, host: HTMLElement): void {
    const event = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
    Object.defineProperty(event, 'target', { value: host });
    keydown.next(event);
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('WebhookTriggerDialogComponent', () => {
    afterEach(() => TestBed.inject(HttpTestingController).verify());

    describe('read-only', () => {
        it('explains why the trigger cannot be edited, under the same title as editing', () => {
            const { host } = render({ trigger: TRIGGER, readonly: true });

            expect(text(host, '.dialog__header')).toBe('Edit Webhook Trigger');
            expect(text(host, '.dialog__readonly-banner')).toBe(BANNER_TEXT);
            expect(
                Array.from(host.querySelectorAll('.dialog__readonly-banner strong'), (strong) => strong.textContent)
            ).toEqual(['edit', 'Use']);
        });

        it('shows the fields as plain text, with no inputs to change them', () => {
            const { host } = render({ trigger: TRIGGER, readonly: true });

            expect(host.querySelectorAll('.dialog__form input, .dialog__form .selector__btn')).toHaveLength(0);
        });

        it('offers only Cancel, which closes without a result', () => {
            const { host, close } = render({ trigger: TRIGGER, readonly: true });

            expect(buttons(host)).toEqual(['Cancel']);
            clickButton(host, 'Cancel');

            expect(close).toHaveBeenCalledExactlyOnceWith(null);
        });

        it('saves nothing when Enter is pressed', () => {
            const { host, httpMock, close, keydown } = render({ trigger: TRIGGER, readonly: true });

            pressEnter(keydown, host);

            httpMock.expectNone(TRIGGER_URL);
            expect(close).not.toHaveBeenCalled();
        });
    });

    describe('editing', () => {
        it('shows the fields as inputs and offers Save, without the read-only banner', () => {
            const { host } = render({ trigger: TRIGGER });

            expect(host.querySelector('.dialog__readonly-banner')).toBeNull();
            expect(
                host.querySelectorAll('.dialog__form .readonly-value, .dialog__form .selector__readonly-value')
            ).toHaveLength(0);
            expect(buttons(host)).toEqual(['Cancel', 'Save']);
        });

        it('saves the trigger when Enter is pressed', () => {
            const { host, httpMock, keydown } = render({ trigger: TRIGGER });

            pressEnter(keydown, host);

            expect(httpMock.expectOne(TRIGGER_URL).request.method).toBe('PATCH');
        });
    });

    describe('switching an ngrok trigger to Direct', () => {
        it('saves it without the ngrok settings', () => {
            const setup = render({ trigger: TRIGGER });

            pick(setup, 'provider_type', 'Direct');
            clickButton(setup.host, 'Save');

            const request = setup.httpMock.expectOne(TRIGGER_URL);
            expect(request.request.method).toBe('PATCH');
            expect(request.request.body.provider_type).toBe('direct');
            expect(request.request.body).not.toHaveProperty('ngrok_config');
            request.flush({ ...TRIGGER, provider_type: 'direct', ngrok_config: null });
        });
    });

    describe('creating a direct trigger', () => {
        const CREATE_URL = '/api/webhook-triggers/';

        it('sends the path, the provider, the auth strategy and any sender, and closes with the saved trigger', () => {
            const setup = render({ trigger: null });
            const saved: WebhookTriggerModel = {
                id: 9,
                path: 'invoices',
                provider_type: 'direct',
                ngrok_config: null,
                live_url: 'https://epicstaff.example.com/webhooks/invoices',
                auth: { kind: 'webhook', secret_tail: null, secret_id: null },
                is_enabled: true,
            };

            typeInto(setup, 'path', 'invoices');
            pick(setup, 'provider_type', 'Direct');
            pick(setup, 'auth_kind', 'Webhook Node');
            clickButton(setup.host, 'Create');

            const request = setup.httpMock.expectOne(CREATE_URL);
            expect(request.request.method).toBe('POST');
            expect(request.request.body).toEqual({
                path: 'invoices',
                provider_type: 'direct',
                auth_kind: 'webhook',
                source_mode: 'any',
                allowed_source_cidrs: [],
                is_enabled: true,
            });
            request.flush(saved);
            expect(setup.close).toHaveBeenCalledExactlyOnceWith(saved);
        });
    });

    describe('allowed senders', () => {
        const LIST_TRIGGER: WebhookTriggerModel = {
            id: 4,
            path: 'orders',
            provider_type: 'direct',
            ngrok_config: null,
            auth: { kind: 'webhook', secret_tail: 'eqwe', secret_id: 7 },
            source_mode: 'list',
            allowed_source_cidrs: ['203.0.113.7/32', '10.0.0.0/8', 'preset:telegram'],
            is_enabled: true,
        };

        function pickSenders(setup: Setup, name: string): void {
            Array.from(setup.host.querySelectorAll<HTMLButtonElement>('.wt-senders .segmented__option'))
                .find((option) => option.textContent?.trim() === name)!
                .click();
            setup.fixture.detectChanges();
        }

        function bannerText(host: HTMLElement): string {
            const banner = host.querySelector<HTMLElement>('app-error-banner');
            return banner && !banner.hidden ? (banner.textContent ?? '').trim() : '';
        }

        it('sends the same senders, as the form shows them, when an edited list trigger is saved unchanged', () => {
            const setup = render({ trigger: LIST_TRIGGER });

            clickButton(setup.host, 'Save');

            const request = setup.httpMock.expectOne(TRIGGER_URL);
            expect(request.request.body).toMatchObject({
                source_mode: 'list',
                allowed_source_cidrs: ['203.0.113.7', '10.0.0.0/8', 'preset:telegram'],
            });
            request.flush(LIST_TRIGGER);
        });

        it('sends the shown senders, single addresses without their prefix, once the trigger was edited', () => {
            const setup = render({ trigger: LIST_TRIGGER });

            typeInto(setup, 'path', 'orders-v2');
            clickButton(setup.host, 'Save');

            const request = setup.httpMock.expectOne(TRIGGER_URL);
            expect(request.request.body).toMatchObject({
                path: 'orders-v2',
                source_mode: 'list',
                allowed_source_cidrs: ['203.0.113.7', '10.0.0.0/8', 'preset:telegram'],
            });
            request.flush(LIST_TRIGGER);
        });

        it('sends an empty list when a list trigger is switched to Any sender', () => {
            const setup = render({ trigger: LIST_TRIGGER });

            pickSenders(setup, 'Any sender');
            clickButton(setup.host, 'Save');

            const request = setup.httpMock.expectOne(TRIGGER_URL);
            expect(request.request.body).toMatchObject({ source_mode: 'any', allowed_source_cidrs: [] });
            request.flush({ ...LIST_TRIGGER, source_mode: 'any', allowed_source_cidrs: [] });
        });

        describe('of a stored mode the app does not write', () => {
            const UNRECOGNISED_MODE_TRIGGER = {
                ...LIST_TRIGGER,
                source_mode: 'unrecognised-mode',
            } as unknown as WebhookTriggerModel;

            it('keeps it when the trigger is saved otherwise changed: neither sender field is sent', () => {
                const setup = render({ trigger: UNRECOGNISED_MODE_TRIGGER });

                typeInto(setup, 'path', 'orders-v2');
                clickButton(setup.host, 'Save');

                const request = setup.httpMock.expectOne(TRIGGER_URL);
                expect(request.request.body).toMatchObject({ path: 'orders-v2' });
                expect(request.request.body).not.toHaveProperty('source_mode');
                expect(request.request.body).not.toHaveProperty('allowed_source_cidrs');
                request.flush(UNRECOGNISED_MODE_TRIGGER);
            });

            it('sends the mode the user picks, even the one shown', () => {
                const setup = render({ trigger: UNRECOGNISED_MODE_TRIGGER });

                pickSenders(setup, 'Any sender');
                clickButton(setup.host, 'Save');

                const request = setup.httpMock.expectOne(TRIGGER_URL);
                expect(request.request.body).toMatchObject({ source_mode: 'any', allowed_source_cidrs: [] });
                request.flush({ ...LIST_TRIGGER, source_mode: 'any', allowed_source_cidrs: [] });
            });
        });

        it('sends a repeated entry as typed: the backend removes repeats itself', () => {
            const setup = render({ trigger: LIST_TRIGGER });
            const input = setup.host.querySelectorAll<HTMLInputElement>('app-string-list input')[1];
            input.value = '203.0.113.7';
            input.dispatchEvent(new Event('input'));
            setup.fixture.detectChanges();

            clickButton(setup.host, 'Save');

            const request = setup.httpMock.expectOne(TRIGGER_URL);
            expect(request.request.body).toMatchObject({
                allowed_source_cidrs: ['203.0.113.7', '203.0.113.7', 'preset:telegram'],
            });
            request.flush(LIST_TRIGGER);
        });

        it.each([
            [
                "allowed_source_cidrs: Not an IP address or CIDR range: '10.0.0.0/255.0.255.0'.",
                "Allowed senders: Not an IP address or CIDR range: '10.0.0.0/255.0.255.0'.",
            ],
            ["source_mode: 'nearby' is not a valid choice.", "Allowed senders: 'nearby' is not a valid choice."],
        ])('shows the refusal %j in the banner as %j, and stays open', (message, shown) => {
            const setup = render({ trigger: LIST_TRIGGER });

            clickButton(setup.host, 'Save');
            setup.httpMock
                .expectOne(TRIGGER_URL)
                .flush({ status_code: 400, code: 'invalid', message }, { status: 400, statusText: 'Bad Request' });
            setup.fixture.detectChanges();

            expect(bannerText(setup.host)).toBe(shown);
            expect(setup.close).not.toHaveBeenCalled();
        });
    });

    describe('online / offline', () => {
        function onlineSwitch(host: HTMLElement): HTMLInputElement | null {
            return host.querySelector<HTMLInputElement>('.wt-online input[type="checkbox"]');
        }

        function pressOnlineSwitch(setup: Setup): void {
            onlineSwitch(setup.host)!.click();
            setup.fixture.detectChanges();
        }

        function saveAndTakeBody(setup: Setup): Record<string, unknown> {
            clickButton(setup.host, 'Save');
            const request = setup.httpMock.expectOne(TRIGGER_URL);
            const body = request.request.body as Record<string, unknown>;
            request.flush(TRIGGER);
            return body;
        }

        it('starts a new trigger online', () => {
            const { host } = render({ trigger: null });

            expect(onlineSwitch(host)?.checked).toBe(true);
            expect(onlineSwitch(host)?.getAttribute('aria-label')).toBe('Online');
            expect(host.querySelector('.wt-online__hint')).toBeNull();
        });

        it('creates a new trigger in the state it was switched to', () => {
            const setup = render({ trigger: null });
            typeInto(setup, 'path', 'invoices');
            pick(setup, 'provider_type', 'Direct');
            pick(setup, 'auth_kind', 'Webhook Node');

            pressOnlineSwitch(setup);
            clickButton(setup.host, 'Create');

            const request = setup.httpMock.expectOne('/api/webhook-triggers/');
            expect(request.request.body).toHaveProperty('is_enabled', false);
            request.flush({ ...TRIGGER, id: 9, path: 'invoices', is_enabled: false });
        });

        it('shows an offline trigger as offline', () => {
            const { host } = render({ trigger: { ...TRIGGER, is_enabled: false } });

            expect(onlineSwitch(host)?.checked).toBe(false);
            expect(text(host, '.wt-online__hint')).toBe(
                'Offline: senders get 404 until the trigger is turned back on.'
            );
        });

        // The dialog may have been opened from a list read before someone else switched the trigger: sending the
        // state it was loaded with would undo that switch.
        it.each([false, true])(
            'sends no state when another field of a trigger with is_enabled: %s is edited',
            (isEnabled) => {
                const setup = render({ trigger: { ...TRIGGER, is_enabled: isEnabled } });

                typeInto(setup, 'path', 'orders-v2');
                const body = saveAndTakeBody(setup);

                expect(body).toHaveProperty('path', 'orders-v2');
                expect(body).not.toHaveProperty('is_enabled');
            }
        );

        // Someone may have switched the trigger since the dialog was opened: an untouched Save must not switch it back.
        it.each([true, false])('sends no state when a trigger with is_enabled: %s is saved untouched', (isEnabled) => {
            const setup = render({ trigger: { ...TRIGGER, is_enabled: isEnabled } });

            const body = saveAndTakeBody(setup);

            expect(body).toHaveProperty('path', 'orders');
            expect(body).not.toHaveProperty('is_enabled');
        });

        it.each<[string, boolean, boolean]>([
            ['takes an online trigger offline', true, false],
            ['brings an offline trigger back online', false, true],
        ])('%s when switched and saved', (_case, storedState, sentState) => {
            const setup = render({ trigger: { ...TRIGGER, is_enabled: storedState } });

            pressOnlineSwitch(setup);

            expect(onlineSwitch(setup.host)?.checked).toBe(sentState);
            expect(saveAndTakeBody(setup)).toHaveProperty('is_enabled', sentState);
        });

        it('sends no state when the switch is pressed and pressed back before saving', () => {
            const setup = render({ trigger: { ...TRIGGER, is_enabled: false } });

            pressOnlineSwitch(setup);
            pressOnlineSwitch(setup);

            expect(onlineSwitch(setup.host)?.checked).toBe(false);
            expect(saveAndTakeBody(setup)).not.toHaveProperty('is_enabled');
        });

        it.each<[boolean, string]>([
            [false, 'Offline'],
            [true, 'Online'],
        ])('shows is_enabled: %s as Status "%s" when read-only', (isEnabled, shown) => {
            const { host } = render({ trigger: { ...TRIGGER, is_enabled: isEnabled }, readonly: true });

            expect(onlineSwitch(host)).toBeNull();
            expect(text(host, '.wt-online app-tooltip')).toBe('Status');
            expect(text(host, '.wt-online__readonly')).toBe(shown);
        });
    });

    describe('saving a change Telegram has to be told about', () => {
        const REGISTRATION_WARNING =
            'The new path was saved, but re-registering it with Telegram failed for one or more nodes and will need ' +
            'to be retried: node 12: Telegram answered 401 Unauthorized.';

        function warningToasts(toasts: ComponentFixture<ToastComponent>): string[] {
            toasts.detectChanges();
            const host = toasts.nativeElement as HTMLElement;
            return Array.from(host.querySelectorAll('.toast-item.warning .toast-message'), (message) =>
                (message.textContent ?? '').trim()
            );
        }

        it.each<[string, WebhookTriggerModel, string[]]>([
            [
                'warns with the server text when registering the bot again failed',
                { ...TRIGGER, path: 'orders-v2', telegram_registration_warning: REGISTRATION_WARNING },
                [REGISTRATION_WARNING],
            ],
            ['shows no warning when registering worked', { ...TRIGGER, path: 'orders-v2' }, []],
        ])('%s, and closes with the saved trigger either way', (_case, saved, expectedWarnings) => {
            const setup = render({ trigger: TRIGGER });
            const toasts = TestBed.createComponent(ToastComponent);
            toasts.detectChanges();

            typeInto(setup, 'path', 'orders-v2');
            clickButton(setup.host, 'Save');
            const request = setup.httpMock.expectOne(TRIGGER_URL);
            expect(request.request.method).toBe('PATCH');
            expect(request.request.body.path).toBe('orders-v2');
            request.flush(saved);

            expect(warningToasts(toasts)).toEqual(expectedWarnings);
            expect(setup.close).toHaveBeenCalledExactlyOnceWith(saved);
        });
    });

    describe('save errors', () => {
        function save(setup: Setup): void {
            clickButton(setup.host, 'Save');
            setup.fixture.detectChanges();
        }

        function answer(setup: Setup, body: object, status: number, statusText: string): void {
            setup.httpMock.expectOne(TRIGGER_URL).flush(body, { status, statusText });
            setup.fixture.detectChanges();
        }

        function bannerText(host: HTMLElement): string {
            const banner = host.querySelector<HTMLElement>('app-error-banner');
            return banner && !banner.hidden ? (banner.textContent ?? '').trim() : '';
        }

        it('shows the server message in the banner, field labels in words, when the save fails with 400', () => {
            const setup = render({ trigger: TRIGGER });

            save(setup);
            answer(setup, SECRET_USE_REFUSAL, 400, 'Bad Request');

            expect(bannerText(setup.host)).toBe(
                'Ngrok config: Auth token secret: Changing the secrets referenced here requires the "Use" permission ' +
                    'on Secrets. The existing selection was left unchanged. Ask an organization admin to grant it.'
            );
            expect(setup.close).not.toHaveBeenCalled();
        });

        it('says why the provider was refused, its field label in words', () => {
            const setup = render({ trigger: TRIGGER });

            save(setup);
            answer(
                setup,
                { status_code: 400, code: 'invalid', message: `provider_type: ${TWILIO_NEEDS_PUBLIC_HTTPS}` },
                400,
                'Bad Request'
            );

            expect(bannerText(setup.host)).toBe(`Provider type: ${TWILIO_NEEDS_PUBLIC_HTTPS}`);
            expect(setup.close).not.toHaveBeenCalled();
        });

        it('clears the banner when the trigger is saved again', () => {
            const setup = render({ trigger: TRIGGER });
            save(setup);
            answer(setup, SECRET_USE_REFUSAL, 400, 'Bad Request');
            expect(bannerText(setup.host)).not.toBe('');

            save(setup);

            expect(bannerText(setup.host)).toBe('');
            answer(setup, TRIGGER, 200, 'OK');
        });

        it('names the flows the backend refused in one toast, and adds no banner, when Run is missing on them', () => {
            const setup = render({ trigger: TRIGGER }, [forbiddenInterceptor]);
            const toasts = TestBed.createComponent(ToastComponent);

            save(setup);
            answer(
                setup,
                {
                    status_code: 403,
                    code: 'trigger_nodes_require_use_permission',
                    message: 'Editing this trigger needs the Run permission on every flow that uses it.',
                    denied_entities: [{ entity_type: 'flow', id: 3, name: 'Billing', action: 'use' }],
                    hidden_denied_count: 1,
                },
                403,
                'Forbidden'
            );
            toasts.detectChanges();

            expect(
                Array.from(
                    (toasts.nativeElement as HTMLElement).querySelectorAll('.toast-item.error .toast-message'),
                    (m) => (m.textContent ?? '').trim()
                )
            ).toEqual([
                'Editing this trigger needs the Run permission on every flow that uses it. Not allowed: Flow "Billing" … and 1 you can\'t see.',
            ]);
            expect(bannerText(setup.host)).toBe('');
            expect(setup.close).not.toHaveBeenCalled();
        });

        it('keeps the generic message for a server error', () => {
            const setup = render({ trigger: TRIGGER });

            save(setup);
            answer(setup, { status_code: 500, code: 'Exception', message: 'Unpredictable error' }, 500, 'Server Error');

            expect(bannerText(setup.host)).toBe('Failed to save webhook trigger.');
        });
    });

    describe('secrets the user cannot see', () => {
        /** A trigger whose ngrok token and auth secret are hidden: both ids read as null, their names come along. */
        const HIDDEN_SECRETS_TRIGGER: WebhookTriggerModel = {
            ...TRIGGER,
            ngrok_config: {
                name: 'orders-tunnel',
                auth_token_secret_id: null,
                domain: null,
                region: 'eu',
                reference_names: { auth_token_secret_id: 'Ngrok token' },
            },
            auth: { kind: 'telegram', secret_tail: null, secret_id: null },
            reference_names: { auth_secret_id: 'Telegram bot secret' },
        };

        function shownSecret(
            host: HTMLElement,
            controlName: string
        ): { text: string; locked: boolean; canPick: boolean } {
            const select = host.querySelector<HTMLElement>(`app-select[formcontrolname="${controlName}"]`)!;
            return {
                text: (select.querySelector('.selector__readonly-value, .selector__text')?.textContent ?? '').trim(),
                locked: select.querySelector('app-hidden-item-lock') !== null,
                canPick: select.querySelector('.selector__btn') !== null,
            };
        }

        it.each<[string, string]>([
            ['ngrok_auth_token_secret_id', 'Ngrok token'],
            ['auth_secret_id', 'Telegram bot secret'],
        ])('shows the hidden %s by name, locked: the backend refuses to replace it', (controlName, name) => {
            const setup = render({ trigger: HIDDEN_SECRETS_TRIGGER });

            expect(shownSecret(setup.host, controlName)).toEqual({ text: name, locked: true, canPick: false });
        });

        it('saves the trigger with both hidden secrets kept: the token goes back null, the auth secret is not sent', () => {
            const setup = render({ trigger: HIDDEN_SECRETS_TRIGGER });

            typeInto(setup, 'path', 'orders-v2');
            clickButton(setup.host, 'Save');
            const request = setup.httpMock.expectOne(TRIGGER_URL);
            request.flush({ ...HIDDEN_SECRETS_TRIGGER, path: 'orders-v2' });

            expect(request.request.body.ngrok_config.auth_token_secret_id).toBeNull();
            expect('auth_secret_id' in request.request.body).toBe(false);
            expect(setup.close).toHaveBeenCalledOnce();
        });

        it('still asks for a token on a trigger without one', () => {
            const setup = render({
                trigger: { ...TRIGGER, ngrok_config: { ...TRIGGER.ngrok_config!, auth_token_secret_id: null } },
            });

            clickButton(setup.host, 'Save');

            setup.httpMock.expectNone(TRIGGER_URL);
            expect(setup.close).not.toHaveBeenCalled();
        });
    });
});
