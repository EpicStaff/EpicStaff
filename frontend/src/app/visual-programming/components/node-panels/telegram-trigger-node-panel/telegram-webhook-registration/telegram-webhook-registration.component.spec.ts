import { HttpErrorResponse, HttpStatusCode } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Observable, of, Subject, throwError } from 'rxjs';

import { FlowsApiService } from '../../../../../features/flows/services/flows-api.service';
import { TelegramWebhookInfo } from '../../../../core/models/telegram-trigger.model';
import { SidePanelService } from '../../../../services/side-panel.service';
import { TelegramWebhookRegistrationComponent } from './telegram-webhook-registration.component';

const REGISTERED_URL = 'https://bots.example.org/webhooks/other-path/';
const EXPECTED_URL = 'https://epicstaff.example.com/webhooks/this-path/';
const NODE_ID = 'telegram-1';
const WARNING = '.telegram-registration__mismatch';
const REGISTER_BUTTON = '.telegram-registration__register button';
// An upgraded trigger's old URL, as `legacy_url` gives it (no trailing slash).
const LEGACY_URL = 'https://epicstaff.example.com/webhooks/this-path';

function webhookInfo(overrides: Partial<TelegramWebhookInfo> = {}): TelegramWebhookInfo {
    return {
        registered_url: EXPECTED_URL,
        expected_url: EXPECTED_URL,
        is_match: true,
        pending_update_count: 0,
        last_error_message: null,
        last_error_date: null,
        registration_blocker: null,
        ...overrides,
    };
}

const NOT_REGISTERED = webhookInfo({ registered_url: null, is_match: false });
const MISMATCH = webhookInfo({ registered_url: REGISTERED_URL, is_match: false });

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface Setup {
    fixture: ComponentFixture<TelegramWebhookRegistrationComponent>;
    getTelegramTriggerWebhookInfo: ReturnType<typeof vi.fn>;
    registerTelegramTriggerWebhook: ReturnType<typeof vi.fn>;
    announcement: () => string;
    clickRegister: () => void;
}

function setup(
    inputs: {
        backendId: number | null;
        botKeySecretId: number | null;
        hasUnsavedConnectionChanges?: boolean;
        readonly?: boolean;
        legacyUrl?: string | null;
    },
    response: () => Observable<TelegramWebhookInfo> = () => of(MISMATCH),
    registerResponse: () => Observable<TelegramWebhookInfo> = () => of(webhookInfo())
): Setup {
    const getTelegramTriggerWebhookInfo = vi.fn(response);
    const registerTelegramTriggerWebhook = vi.fn(registerResponse);
    TestBed.configureTestingModule({
        providers: [
            { provide: FlowsApiService, useValue: { getTelegramTriggerWebhookInfo, registerTelegramTriggerWebhook } },
        ],
    });
    const fixture = TestBed.createComponent(TelegramWebhookRegistrationComponent);
    fixture.componentRef.setInput('nodeId', NODE_ID);
    fixture.componentRef.setInput('backendId', inputs.backendId);
    fixture.componentRef.setInput('botKeySecretId', inputs.botKeySecretId);
    fixture.componentRef.setInput('hasUnsavedConnectionChanges', inputs.hasUnsavedConnectionChanges ?? false);
    fixture.componentRef.setInput('readonly', inputs.readonly ?? false);
    fixture.componentRef.setInput('legacyUrl', inputs.legacyUrl ?? null);
    fixture.detectChanges();
    return {
        fixture,
        getTelegramTriggerWebhookInfo,
        registerTelegramTriggerWebhook,
        announcement: () =>
            query(fixture, '.telegram-registration__announcement')?.textContent?.replace(/\s+/g, ' ').trim() ?? '',
        clickRegister: () => {
            query(fixture, REGISTER_BUTTON)?.click();
            fixture.detectChanges();
        },
    };
}

function query(fixture: ComponentFixture<unknown>, selector: string): HTMLElement | null {
    return (fixture.nativeElement as HTMLElement).querySelector(selector);
}

function registerButton(fixture: ComponentFixture<unknown>): HTMLButtonElement | null {
    return query(fixture, REGISTER_BUTTON) as HTMLButtonElement | null;
}

/** The match state on screen: this trigger's URL is registered and nothing warns about it. */
function expectMatchShown(fixture: ComponentFixture<unknown>): void {
    expect(query(fixture, '.telegram-registration__registered-url')?.textContent?.trim()).toBe(EXPECTED_URL);
    expect(query(fixture, WARNING)).toBeNull();
}

describe('TelegramWebhookRegistrationComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('registers the saved node by its backend id and shows the returned status', () => {
        const { fixture, registerTelegramTriggerWebhook, clickRegister } = setup({ backendId: 12, botKeySecretId: 5 });

        clickRegister();

        expect(registerTelegramTriggerWebhook).toHaveBeenCalledExactlyOnceWith(12);
        expectMatchShown(fixture);
        expect(registerButton(fixture)).toBeNull();
        fixture.destroy();
    });

    it('offers no Register to a user who cannot change the flow', () => {
        const { fixture } = setup({ backendId: 12, botKeySecretId: 5, readonly: true });

        expect(query(fixture, WARNING)).not.toBeNull();
        expect(registerButton(fixture)).toBeNull();
        fixture.destroy();
    });

    it.each([
        ['an unsaved node', { backendId: null, botKeySecretId: 5 }],
        ['a node without a saved bot key', { backendId: 12, botKeySecretId: null }],
    ])('never calls the API for %s, even after a graph save', (_label, inputs) => {
        const { fixture, getTelegramTriggerWebhookInfo } = setup(inputs);

        TestBed.inject(SidePanelService).notifyGraphSaved();
        fixture.detectChanges();

        expect(getTelegramTriggerWebhookInfo).not.toHaveBeenCalled();
        expect(registerButton(fixture)).toBeNull();
        fixture.destroy();
    });

    // `is_match` is false for "nothing registered" too; only a different URL, or none, needs Register.
    it.each<[string, TelegramWebhookInfo, boolean]>([
        ['Telegram delivers to this trigger', webhookInfo(), false],
        ['nothing is registered', NOT_REGISTERED, true],
        [
            "this trigger's URL is unknown",
            webhookInfo({ registered_url: REGISTERED_URL, expected_url: null, is_match: null }),
            false,
        ],
    ])('offers Register only when it helps: %s', (_label, info, offered) => {
        const { fixture } = setup({ backendId: 12, botKeySecretId: 5 }, () => of(info));

        expect(registerButton(fixture) !== null).toBe(offered);
        fixture.destroy();
    });

    it.each<[string, string, string | null, boolean]>([
        ['the old URL with the trailing slash Telegram adds', `${LEGACY_URL}/`, LEGACY_URL, true],
        ['the old URL without a trailing slash', LEGACY_URL, LEGACY_URL, true],
        ['a URL that is neither this trigger URL nor its old one', REGISTERED_URL, LEGACY_URL, false],
        ['an old-form URL while the trigger has no old URL', `${LEGACY_URL}/`, null, false],
    ])(
        'tells whether the bot still receives messages, registered at %s',
        (_label, registeredUrl, legacyUrl, registeredAtOldUrl) => {
            const { fixture, announcement } = setup({ backendId: 12, botKeySecretId: 5, legacyUrl }, () =>
                of(webhookInfo({ registered_url: registeredUrl, is_match: false }))
            );

            expect(announcement()).not.toBe('');
            expect(query(fixture, '.telegram-registration__legacy-registration') !== null).toBe(registeredAtOldUrl);
            expect(registerButton(fixture)?.disabled).toBe(false);
            fixture.destroy();
        }
    );

    it.each([
        { user: 'who can change the flow, with how to fix it', readonly: false },
        { user: 'who cannot, without how to fix it', readonly: true },
    ])('explains a secret still holding its placeholder value to a user $user', ({ readonly }) => {
        const { fixture } = setup({ backendId: 12, botKeySecretId: 5, readonly }, () =>
            of({
                ...NOT_REGISTERED,
                registration_blocker: { code: 'secret_needs_value', message: 'Server says no.' },
            })
        );

        const blocker = query(fixture, '.telegram-registration__blocker')?.textContent ?? '';
        expect(blocker).toContain('placeholder value');
        // The server's own words are for a blocker this UI has no text for.
        expect(blocker).not.toContain('Server says no.');
        expect(blocker.includes('Settings > Secrets')).toBe(!readonly);
        fixture.destroy();
    });

    // A single-node save does not emit graphSaved$; only this node's finished save refetches.
    it.each([
        ['this node', NODE_ID, 2],
        ['another node', 'another-node', 1],
    ])('fetches %s once a single-node save of it finishes', (_label, savedNodeId, fetches) => {
        const { fixture, getTelegramTriggerWebhookInfo } = setup({ backendId: 12, botKeySecretId: 5 });
        const sidePanelService = TestBed.inject(SidePanelService);

        sidePanelService.markNodeSaving(savedNodeId);
        fixture.detectChanges();
        expect(getTelegramTriggerWebhookInfo).toHaveBeenCalledTimes(1);

        sidePanelService.clearNodeSaving();
        fixture.detectChanges();
        expect(getTelegramTriggerWebhookInfo).toHaveBeenCalledTimes(fetches);
        fixture.destroy();
    });

    it('fetches once a newly saved node receives its backendId', () => {
        const { fixture, getTelegramTriggerWebhookInfo } = setup({ backendId: null, botKeySecretId: 5 });

        fixture.componentRef.setInput('backendId', 12);
        fixture.detectChanges();

        expect(getTelegramTriggerWebhookInfo).toHaveBeenCalledExactlyOnceWith(12);
        fixture.destroy();
    });

    it('keeps only the latest response when checks overlap', () => {
        const firstResponse = new Subject<TelegramWebhookInfo>();
        const responses = [firstResponse, of(webhookInfo())];
        const { fixture } = setup({ backendId: 12, botKeySecretId: 5 }, () => responses.shift()!);

        TestBed.inject(SidePanelService).notifyGraphSaved();
        firstResponse.next(MISMATCH);
        fixture.detectChanges();

        expectMatchShown(fixture);
        fixture.destroy();
    });

    describe('Register', () => {
        it('sends one request however often it is clicked while registering', () => {
            const pending = new Subject<TelegramWebhookInfo>();
            const { fixture, registerTelegramTriggerWebhook, clickRegister } = setup(
                { backendId: 12, botKeySecretId: 5 },
                () => of(NOT_REGISTERED),
                () => pending
            );

            clickRegister();
            clickRegister();

            expect(registerTelegramTriggerWebhook).toHaveBeenCalledTimes(1);
            expect(registerButton(fixture)?.disabled).toBe(true);
            fixture.destroy();
        });

        it('is not sent while the form has unsaved connection changes', () => {
            const { fixture, registerTelegramTriggerWebhook, clickRegister } = setup(
                { backendId: 12, botKeySecretId: 5, hasUnsavedConnectionChanges: true },
                () => of(NOT_REGISTERED)
            );

            clickRegister();

            expect(registerButton(fixture)?.disabled).toBe(true);
            expect(registerTelegramTriggerWebhook).not.toHaveBeenCalled();
            fixture.destroy();
        });

        it('is withdrawn once a 409 reports what blocks registration', () => {
            const { fixture, clickRegister } = setup(
                { backendId: 12, botKeySecretId: 5 },
                () => of(NOT_REGISTERED),
                () =>
                    throwError(
                        () =>
                            new HttpErrorResponse({
                                status: HttpStatusCode.Conflict,
                                error: {
                                    type: 'client_error',
                                    errors: [
                                        {
                                            code: 'telegram_registration_blocked',
                                            detail: 'Registration is blocked.',
                                            attr: null,
                                            context: {
                                                registration_blocker: {
                                                    code: 'no_telegram_secret',
                                                    message: 'Server says no.',
                                                },
                                            },
                                        },
                                    ],
                                },
                            })
                    )
            );

            clickRegister();

            expect(query(fixture, '.telegram-registration__blocker')).not.toBeNull();
            expect(registerButton(fixture)).toBeNull();
            fixture.destroy();
        });

        it('is not offered while the status reports a registration blocker', () => {
            const { fixture } = setup({ backendId: 12, botKeySecretId: 5 }, () =>
                of(
                    webhookInfo({
                        registered_url: REGISTERED_URL,
                        is_match: false,
                        registration_blocker: { code: 'auth_kind_conflict', message: 'Server says no.' },
                    })
                )
            );

            expect(query(fixture, WARNING)).not.toBeNull();
            expect(registerButton(fixture)).toBeNull();
            fixture.destroy();
        });

        it.each<
            [
                string,
                (
                    sidePanelService: SidePanelService,
                    fixture: ComponentFixture<TelegramWebhookRegistrationComponent>
                ) => void,
            ]
        >([
            ['a graph save', (sidePanelService) => sidePanelService.notifyGraphSaved()],
            [
                "this node's single-node save",
                (sidePanelService, fixture) => {
                    sidePanelService.markNodeSaving(NODE_ID);
                    fixture.detectChanges();
                    sidePanelService.clearNodeSaving();
                },
            ],
            ['a new saved bot key', (_sidePanelService, fixture) => fixture.componentRef.setInput('botKeySecretId', 6)],
        ])('lets %s during Register finish the POST, shows its result, then fetches once', (_label, interrupt) => {
            const pendingRegister = new Subject<TelegramWebhookInfo>();
            const refetch = new Subject<TelegramWebhookInfo>();
            const responses = [of(NOT_REGISTERED), refetch];
            const { fixture, getTelegramTriggerWebhookInfo, clickRegister } = setup(
                { backendId: 12, botKeySecretId: 5 },
                () => responses.shift()!,
                () => pendingRegister
            );
            clickRegister();

            interrupt(TestBed.inject(SidePanelService), fixture);
            fixture.detectChanges();
            expect(getTelegramTriggerWebhookInfo).toHaveBeenCalledTimes(1);
            expect(pendingRegister.observed).toBe(true);

            pendingRegister.next(webhookInfo());
            pendingRegister.complete();
            fixture.detectChanges();

            expect(getTelegramTriggerWebhookInfo).toHaveBeenCalledTimes(2);
            refetch.next(webhookInfo());
            fixture.detectChanges();
            expectMatchShown(fixture);
            fixture.destroy();
        });

        it('shows the Register result without a refetch when nothing came in meanwhile', () => {
            const { fixture, getTelegramTriggerWebhookInfo, clickRegister } = setup(
                { backendId: 12, botKeySecretId: 5 },
                () => of(NOT_REGISTERED)
            );

            clickRegister();

            expect(getTelegramTriggerWebhookInfo).toHaveBeenCalledTimes(1);
            expectMatchShown(fixture);
            fixture.destroy();
        });
    });
});
