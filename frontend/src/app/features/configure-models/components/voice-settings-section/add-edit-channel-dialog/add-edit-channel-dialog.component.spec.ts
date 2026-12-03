import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, forwardRef, input, output } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import { WebhookTriggerFieldComponent } from '@shared/components';
import { CreateTwilioChannelRequest, RealtimeChannel, TwilioChannel, WebhookTriggerModel } from '@shared/models';
import { RealtimeChannelService, SecretsApiService, TwilioPhoneNumber, WebhookTriggerService } from '@shared/services';
import { NEVER, Observable, of, Subject, throwError } from 'rxjs';

import { ToastService } from '../../../../../services/notifications';
import { AgentDefinitionsApiService } from '../../../../agent-definitions/services/agent-definitions-api.service';
import { AddEditChannelDialogComponent } from './add-edit-channel-dialog.component';

const CREATED_CHANNEL: RealtimeChannel = {
    id: 3,
    name: 'Support line',
    channel_type: 'twilio',
    token: 'channel-token',
    realtime_agent: null,
    realtime_agent_definition: null,
    is_enabled: true,
    created_by: null,
    created_at: null,
    last_edited_by: null,
    last_edited_at: null,
};

/** The 400 the backend sends when the Twilio settings would reference a secret the caller may not use. */
const SECRET_USE_REFUSAL = new HttpErrorResponse({
    status: 400,
    error: {
        type: 'client_error',
        errors: [
            {
                code: 'invalid',
                detail:
                    'Changing the secrets referenced here requires the "Use" permission on Secrets. ' +
                    'The existing selection was left unchanged. Ask an organization admin to grant it.',
                attr: 'auth_token_secret_id',
                context: null,
            },
        ],
    },
});

const TWILIO_NEEDS_PUBLIC_HTTPS =
    "Twilio needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this server's https address, or use Ngrok.";

/** The 400 the backend sends when the picked trigger is direct but this server has no public https address. */
const UNREACHABLE_TRIGGER_REFUSAL = new HttpErrorResponse({
    status: 400,
    error: {
        type: 'client_error',
        errors: [{ code: 'invalid', detail: TWILIO_NEEDS_PUBLIC_HTTPS, attr: 'webhook_trigger', context: null }],
    },
});

const SERVER_ERROR = new HttpErrorResponse({
    status: 500,
    error: {
        type: 'server_error',
        errors: [{ code: 'Exception', detail: 'Unpredictable error', attr: null, context: null }],
    },
});

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Stands in for the webhook trigger field, which loads triggers and secrets of its own; none play a part here. */
@Component({
    selector: 'app-webhook-trigger-field',
    template: '',
    providers: [
        { provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => WebhookTriggerFieldStubComponent), multi: true },
    ],
})
class WebhookTriggerFieldStubComponent implements ControlValueAccessor {
    readonly pathRequired = input(true);
    readonly showAuth = input(true);
    readonly existingAuthKindFilter = input<string | null>(null);
    readonly triggerResolved = output<WebhookTriggerModel | null>();

    writeValue(): void {}
    registerOnChange(): void {}
    registerOnTouched(): void {}
}

type TwilioRowSent = Omit<TwilioChannel, 'webhook_trigger'>;
type TwilioSave = (row: TwilioRowSent) => Observable<TwilioChannel>;
type PhoneNumberLookup = () => Observable<TwilioPhoneNumber[]>;

const SUPPORT_PHONE: TwilioPhoneNumber = {
    sid: 'PN1',
    phone_number: '+15550100',
    friendly_name: 'Support',
    voice_url: null,
};

const TRIGGER = { id: 7 } as WebhookTriggerModel;

/** The server saves the Twilio row as sent, with the trigger attached. */
const saveAsSent: TwilioSave = (row) => of({ ...row, webhook_trigger: TRIGGER });

/** A channel saved earlier with its Twilio number and trigger, as the edit dialog opens it. */
const EDITED_CHANNEL: RealtimeChannel = {
    ...CREATED_CHANNEL,
    twilio: {
        channel: CREATED_CHANNEL.id,
        account_sid: 'AC123',
        auth_token_secret_id: 5,
        phone_number: '+15550100',
        webhook_trigger: TRIGGER,
    },
};

interface DialogSetup {
    /** Opens the dialog to edit this channel; without it the dialog is for a new channel. */
    channel?: RealtimeChannel;
    getPhoneNumbersForChannel?: PhoneNumberLookup;
    configureWebhook?: () => Observable<unknown>;
    /** Answers saving the trigger edited in the dialog; left out, that save stays in flight. */
    updateWebhookTrigger?: () => Observable<WebhookTriggerModel>;
    /** Answers creating a trigger from the dialog's inline draft; left out, that save stays in flight. */
    createWebhookTrigger?: () => Observable<WebhookTriggerModel>;
    /** Renders the real webhook trigger field instead of its stand-in. */
    realTriggerField?: boolean;
    /** The triggers the real field lists. */
    triggers?: WebhookTriggerModel[];
}

/**
 * Renders the dialog. For a new channel, creating the channel succeeds, the Twilio settings save answers through
 * `createTwilioChannel`, and updating a channel saved by an earlier attempt stays in flight. For an edited channel,
 * both updates are saved as sent. The phone number lookup and the webhook setup answer through `setup`; trigger 7
 * resolves to `TRIGGER`.
 */
function render(
    createTwilioChannel: TwilioSave,
    {
        channel,
        getPhoneNumbersForChannel = () => of([]),
        configureWebhook = () => of({}),
        updateWebhookTrigger = () => NEVER,
        createWebhookTrigger = () => NEVER,
        realTriggerField = false,
        triggers = [],
    }: DialogSetup = {}
): ComponentFixture<AddEditChannelDialogComponent> {
    TestBed.configureTestingModule({
        providers: [
            {
                provide: DialogRef,
                useValue: { keydownEvents: new Subject<KeyboardEvent>(), close: vi.fn() } as unknown as DialogRef,
            },
            {
                provide: DIALOG_DATA,
                useValue: channel ? { channel, action: 'update' } : { channel: null, action: 'create' },
            },
            {
                provide: RealtimeChannelService,
                useValue: {
                    createChannel: () => of(CREATED_CHANNEL),
                    updateChannel: () => (channel ? of({}) : NEVER),
                    createTwilioChannel,
                    updateTwilioChannel: saveAsSent,
                    getPhoneNumbersForChannel,
                    configureWebhook,
                    channelsChanged$: new Subject<void>(),
                } as unknown as RealtimeChannelService,
            },
            { provide: AgentDefinitionsApiService, useValue: { getAgentDefinitions: () => of([]) } },
            {
                provide: WebhookTriggerService,
                useValue: {
                    getById: () => of(TRIGGER),
                    update: updateWebhookTrigger,
                    create: createWebhookTrigger,
                    list: () => of(triggers),
                    changed$: new Subject<void>(),
                },
            },
            {
                provide: SecretsApiService,
                useValue: { getSecrets: () => of([]), getBinnedSecrets: () => of([]) } as unknown as SecretsApiService,
            },
        ],
    });
    if (!realTriggerField) {
        TestBed.overrideComponent(AddEditChannelDialogComponent, {
            remove: { imports: [WebhookTriggerFieldComponent] },
            add: { imports: [WebhookTriggerFieldStubComponent] },
        });
    }
    const fixture = TestBed.createComponent(AddEditChannelDialogComponent);
    fixture.detectChanges();
    if (!channel) {
        fixture.componentInstance.form.patchValue({
            name: 'Support line',
            account_sid: 'AC123',
            auth_token_secret_id: 5,
        });
    }
    return fixture;
}

function submit(fixture: ComponentFixture<AddEditChannelDialogComponent>): void {
    fixture.componentInstance.onSubmit();
    fixture.detectChanges();
}

function bannerText(fixture: ComponentFixture<AddEditChannelDialogComponent>): string {
    const banner = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('app-error-banner');
    return banner && !banner.hidden ? (banner.textContent ?? '').trim() : '';
}

describe('AddEditChannelDialogComponent save errors', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('shows a refused Twilio settings save in the banner, with the field label in words', () => {
        const fixture = render(() => throwError(() => SECRET_USE_REFUSAL));

        submit(fixture);

        expect(bannerText(fixture)).toBe(
            'Auth token secret: Changing the secrets referenced here requires the "Use" permission on Secrets. ' +
                'The existing selection was left unchanged. Ask an organization admin to grant it.'
        );
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });

    it('says why Twilio cannot reach the picked trigger instead of the generic failure', () => {
        const fixture = render(() => throwError(() => UNREACHABLE_TRIGGER_REFUSAL));

        submit(fixture);

        expect(bannerText(fixture)).toBe(`Webhook trigger: ${TWILIO_NEEDS_PUBLIC_HTTPS}`);
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });

    it('clears the banner when the channel is saved again', () => {
        const fixture = render(() => throwError(() => SECRET_USE_REFUSAL));
        submit(fixture);
        expect(bannerText(fixture)).not.toBe('');

        submit(fixture);

        expect(bannerText(fixture)).toBe('');
    });

    it("keeps the step's own message for a server error", () => {
        const fixture = render(() => throwError(() => SERVER_ERROR));

        submit(fixture);

        expect(bannerText(fixture)).toBe('Channel saved but Twilio settings failed to save.');
    });
});

describe('AddEditChannelDialogComponent phone numbers', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        localStorage.clear();
    });
    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    it('asks the server in every dialog and keeps the account and its numbers out of the browser storage', () => {
        const lookup = vi.fn<PhoneNumberLookup>(() => of([SUPPORT_PHONE]));

        render(() => NEVER, { getPhoneNumbersForChannel: lookup }).componentInstance.onPhoneSelectOpened();
        TestBed.resetTestingModule();
        const reopened = render(() => NEVER, { getPhoneNumbersForChannel: lookup }).componentInstance;
        reopened.onPhoneSelectOpened();

        expect(lookup).toHaveBeenCalledTimes(2);
        expect(reopened.phoneNumberItems().map((item) => item.value)).toEqual([null, '+15550100']);
        expect(localStorage.length).toBe(0);
    });

    it('asks the server once while the same dialog stays open', () => {
        const lookup = vi.fn<PhoneNumberLookup>(() => of([SUPPORT_PHONE]));
        const dialog = render(() => NEVER, { getPhoneNumbersForChannel: lookup }).componentInstance;

        dialog.onPhoneSelectOpened();
        dialog.onPhoneSelectOpened();

        expect(lookup).toHaveBeenCalledTimes(1);
    });
});

describe('AddEditChannelDialogComponent webhook setup on save', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** Saves a new channel with a phone number and a trigger picked, before the dialog has loaded any numbers. */
    function saveBeforeNumbersLoaded(setup: DialogSetup): ComponentFixture<AddEditChannelDialogComponent> {
        const fixture = render(saveAsSent, setup);
        fixture.componentInstance.form.patchValue({ phone_number: '+15550100', webhook_trigger: TRIGGER.id });
        submit(fixture);
        return fixture;
    }

    it('points the webhook at the channel when an edit is saved before the numbers loaded on open', () => {
        const loadOnOpen = new Subject<TwilioPhoneNumber[]>();
        const lookups = [loadOnOpen, of([SUPPORT_PHONE])];
        const configureWebhook = vi.fn(() => of({}));
        const fixture = render(saveAsSent, {
            channel: EDITED_CHANNEL,
            getPhoneNumbersForChannel: () => lookups.shift()!,
            configureWebhook,
        });

        submit(fixture);

        expect(configureWebhook).toHaveBeenCalledWith('PN1', 'channel-token');
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });

    it('points the webhook at the channel when the edit is saved again after the numbers failed to load', () => {
        const lookups = [throwError(() => SERVER_ERROR), throwError(() => SERVER_ERROR), of([SUPPORT_PHONE])];
        const configureWebhook = vi.fn(() => of({}));
        const fixture = render(saveAsSent, {
            channel: EDITED_CHANNEL,
            getPhoneNumbersForChannel: () => lookups.shift()!,
            configureWebhook,
        });
        submit(fixture);
        expect(bannerText(fixture)).not.toBe('');

        submit(fixture);

        expect(configureWebhook).toHaveBeenCalledWith('PN1', 'channel-token');
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });

    it('looks the number up and points its webhook at the channel', () => {
        const configureWebhook = vi.fn(() => of({}));

        saveBeforeNumbersLoaded({ getPhoneNumbersForChannel: () => of([SUPPORT_PHONE]), configureWebhook });

        expect(configureWebhook).toHaveBeenCalledWith('PN1', 'channel-token');
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });

    it('keeps the dialog open and says so when the number is not on the Twilio account', () => {
        const configureWebhook = vi.fn(() => of({}));

        const fixture = saveBeforeNumbersLoaded({ getPhoneNumbersForChannel: () => of([]), configureWebhook });

        expect(bannerText(fixture)).toBe(
            'Channel saved but +15550100 is not a number on this Twilio account, so its webhook was not configured.'
        );
        expect(configureWebhook).not.toHaveBeenCalled();
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });

    it('keeps the dialog open and says so when the numbers fail to load', () => {
        const fixture = saveBeforeNumbersLoaded({ getPhoneNumbersForChannel: () => throwError(() => SERVER_ERROR) });

        expect(bannerText(fixture)).toBe(
            'Channel saved but the Twilio phone numbers failed to load, so the webhook was not configured.'
        );
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });
});

describe('AddEditChannelDialogComponent saving a trigger Telegram has to be told about', () => {
    const REGISTRATION_WARNING =
        'The new path was saved, but re-registering it with Telegram failed for one or more nodes and will need ' +
        'to be retried: node 12: Telegram answered 401 Unauthorized.';

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** The warning toasts the app shows now. */
    function warningToasts(): string[] {
        let shown: string[] = [];
        TestBed.inject(ToastService)
            .toasts$.subscribe((toasts) => {
                shown = toasts.filter((toast) => toast.type === 'warning').map((toast) => toast.message);
            })
            .unsubscribe();
        return shown;
    }

    it.each<[string, WebhookTriggerModel, string[]]>([
        [
            'warns once with the server text when registering the bot again failed',
            { ...TRIGGER, path: 'voice-v2', telegram_registration_warning: REGISTRATION_WARNING },
            [REGISTRATION_WARNING],
        ],
        ['shows no warning when registering worked', { ...TRIGGER, path: 'voice-v2' }, []],
    ])('%s', (_case, saved, expectedWarnings) => {
        const fixture = render(saveAsSent, {
            channel: EDITED_CHANNEL,
            getPhoneNumbersForChannel: () => of([SUPPORT_PHONE]),
            updateWebhookTrigger: () => of(saved),
        });
        fixture.componentInstance.form.patchValue({ webhook_trigger: { ...TRIGGER, path: 'voice-v2' } });

        submit(fixture);

        expect(warningToasts()).toEqual(expectedWarnings);
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });
});

describe('AddEditChannelDialogComponent offline trigger', () => {
    const CALLS_REFUSED_NOTE = 'This trigger is offline. Calls to the channel are refused until it is back online.';
    const LIVE_URL = 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/voice';
    const DIRECT_TRIGGER: WebhookTriggerModel = {
        id: 7,
        path: 'voice',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: LIVE_URL,
        auth: { kind: 'twilio', secret_tail: 'a1b2', secret_id: null },
        is_enabled: true,
    };
    const NGROK_TRIGGER: WebhookTriggerModel = {
        ...DIRECT_TRIGGER,
        provider_type: 'ngrok',
        ngrok_config: { name: 'Voice tunnel', auth_token_secret_id: 9, domain: null, region: 'eu' },
    };

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function open(trigger: WebhookTriggerModel): HTMLElement {
        const fixture = render(saveAsSent, {
            channel: { ...EDITED_CHANNEL, twilio: { ...EDITED_CHANNEL.twilio!, webhook_trigger: trigger } },
            realTriggerField: true,
            triggers: [trigger],
        });
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function textOf(element: Element | null): string | undefined {
        return element?.textContent?.replace(/\s+/g, ' ').trim();
    }

    it('shows "Offline" beside the URL a direct trigger keeps, and that calls go on', () => {
        const host = open({ ...DIRECT_TRIGGER, is_enabled: false });

        expect(textOf(host.querySelector('.wt-hint--with-tag span'))).toBe(`URL: ${LIVE_URL}`);
        expect(host.textContent).not.toContain('Live URL');
        expect(textOf(host.querySelector('app-webhook-trigger-offline-tag'))).toBe('Offline');
        expect(textOf(host.querySelector('app-hint-message'))).toBe(CALLS_REFUSED_NOTE);
    });

    it('shows "Offline" for an ngrok trigger, which has no URL while its tunnel is closed, and that calls stop', () => {
        const host = open({ ...NGROK_TRIGGER, live_url: null, is_enabled: false });

        expect(textOf(host.querySelector('app-webhook-trigger-offline-tag'))).toBe('Offline');
        expect(host.textContent).not.toContain('Live URL');
        expect(textOf(host.querySelector('app-hint-message'))).toBe(CALLS_REFUSED_NOTE);
    });

    it.each<[string, WebhookTriggerModel]>([
        ['direct', DIRECT_TRIGGER],
        ['ngrok', NGROK_TRIGGER],
    ])(
        'shows the live URL and no offline note for an online %s trigger, and offers no switch here',
        (_case, trigger) => {
            const host = open(trigger);

            expect(host.textContent).toContain(`Live URL: ${LIVE_URL}`);
            expect(host.querySelector('app-webhook-trigger-offline-tag')).toBeNull();
            expect(host.querySelector('app-hint-message')).toBeNull();
            expect(host.querySelector('.wt-online')).toBeNull();
        }
    );
});

describe('AddEditChannelDialogComponent inline trigger without a path', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('creates no trigger from a sender list chosen before a path is typed, and saves the channel without one', () => {
        const createWebhookTrigger = vi.fn(() => of(TRIGGER));
        // The save stand-in is typed without the trigger it attaches; the dialog sends one, as the request type says.
        const twilioRowsSent: CreateTwilioChannelRequest[] = [];
        const fixture = render(
            (row) => {
                twilioRowsSent.push(row as CreateTwilioChannelRequest);
                return saveAsSent(row);
            },
            { realTriggerField: true, createWebhookTrigger }
        );
        const host = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();

        Array.from(host.querySelectorAll<HTMLButtonElement>('.wt-senders .segmented__option'))
            .find((option) => option.textContent?.trim() === 'Only these addresses')!
            .click();
        fixture.detectChanges();
        submit(fixture);

        expect(createWebhookTrigger).not.toHaveBeenCalled();
        expect(twilioRowsSent.map((row) => row.webhook_trigger)).toEqual([null]);
    });
});
