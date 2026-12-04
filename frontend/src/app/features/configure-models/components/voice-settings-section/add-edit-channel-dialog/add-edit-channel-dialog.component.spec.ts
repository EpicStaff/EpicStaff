import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { CreateTwilioChannelRequest, RealtimeChannel, TwilioChannel } from '@shared/models';
import { RealtimeChannelService, SecretsApiService, TwilioPhoneNumber } from '@shared/services';
import { NEVER, Observable, of, Subject, throwError } from 'rxjs';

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
    "Twilio needs a public https address. Set WEBHOOK_PUBLIC_BASE_URL to this server's https address.";

/** The 400 the Twilio setup step answers while this server has no public https address. */
const PUBLIC_HTTPS_REFUSAL = new HttpErrorResponse({
    status: 400,
    error: {
        type: 'client_error',
        errors: [{ code: 'twilio_invalid_request', detail: TWILIO_NEEDS_PUBLIC_HTTPS, attr: null, context: null }],
    },
});

const SERVER_ERROR = new HttpErrorResponse({
    status: 500,
    error: {
        type: 'server_error',
        errors: [{ code: 'Exception', detail: 'Unpredictable error', attr: null, context: null }],
    },
});

const VOICE_URL = 'https://staff.example.com/voice/channel-token';

// jsdom has no ResizeObserver; app-button's overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

type TwilioSave = (row: CreateTwilioChannelRequest) => Observable<TwilioChannel>;
type PhoneNumberLookup = () => Observable<TwilioPhoneNumber[]>;

const SUPPORT_PHONE: TwilioPhoneNumber = {
    sid: 'PN1',
    phone_number: '+15550100',
    friendly_name: 'Support',
    voice_url: null,
};

/** The server saves the Twilio row as sent and answers with the voice address and this verdict on it. */
function saveAs(voiceUrlError: string | null): TwilioSave {
    return (row) =>
        of({ ...row, phone_number: row.phone_number ?? null, voice_url: VOICE_URL, voice_url_error: voiceUrlError });
}

/** The server saves the Twilio row as sent; Twilio can reach the voice address. */
const saveAsSent: TwilioSave = saveAs(null);

/** A channel saved earlier with its Twilio number, as the edit dialog opens it. */
const EDITED_CHANNEL: RealtimeChannel = {
    ...CREATED_CHANNEL,
    twilio: {
        channel: CREATED_CHANNEL.id,
        account_sid: 'AC123',
        auth_token_secret_id: 5,
        phone_number: '+15550100',
        voice_url: VOICE_URL,
        voice_url_error: null,
    },
};

interface DialogSetup {
    /** Opens the dialog to edit this channel; without it the dialog is for a new channel. */
    channel?: RealtimeChannel;
    /** The public-https verdict the Voice section hands the dialog. */
    voiceUrlError?: string | null;
    getPhoneNumbersForChannel?: PhoneNumberLookup;
    configureWebhook?: () => Observable<unknown>;
    /** Answers updating an existing Twilio row; saved as sent when left out. */
    updateTwilioChannel?: TwilioSave;
}

/**
 * Renders the dialog. For a new channel, creating the channel succeeds, the Twilio settings save answers through
 * `createTwilioChannel`, and updating a channel saved by an earlier attempt stays in flight. For an edited channel,
 * both updates are saved as sent. The phone number lookup and the webhook setup answer through `setup`.
 */
function render(
    createTwilioChannel: TwilioSave,
    {
        channel,
        voiceUrlError = null,
        getPhoneNumbersForChannel = () => of([]),
        configureWebhook = () => of({}),
        updateTwilioChannel = saveAsSent,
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
                useValue: channel
                    ? { channel, action: 'update', voiceUrlError }
                    : { channel: null, action: 'create', voiceUrlError },
            },
            {
                provide: RealtimeChannelService,
                useValue: {
                    createChannel: () => of(CREATED_CHANNEL),
                    updateChannel: () => (channel ? of({}) : NEVER),
                    createTwilioChannel,
                    updateTwilioChannel,
                    getPhoneNumbersForChannel,
                    configureWebhook,
                    channelsChanged$: new Subject<void>(),
                } as unknown as RealtimeChannelService,
            },
            { provide: AgentDefinitionsApiService, useValue: { getAgentDefinitions: () => of([]) } },
            {
                provide: SecretsApiService,
                useValue: { getSecrets: () => of([]), getBinnedSecrets: () => of([]) } as unknown as SecretsApiService,
            },
        ],
    });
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

    /** Saves a new channel with a phone number picked, before the dialog has loaded any numbers. */
    function saveBeforeNumbersLoaded(
        setup: DialogSetup,
        createTwilioChannel: TwilioSave = saveAsSent
    ): ComponentFixture<AddEditChannelDialogComponent> {
        const fixture = render(createTwilioChannel, setup);
        fixture.componentInstance.form.patchValue({ phone_number: '+15550100' });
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

    it('saves but leaves Twilio alone when the saved row has a voice_url_error', () => {
        const configureWebhook = vi.fn(() => of({}));

        saveBeforeNumbersLoaded(
            { getPhoneNumbersForChannel: () => of([SUPPORT_PHONE]), configureWebhook },
            saveAs(TWILIO_NEEDS_PUBLIC_HTTPS)
        );

        expect(configureWebhook).not.toHaveBeenCalled();
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });

    it('keeps the dialog open with the server text when Twilio setup is refused for the address', () => {
        const fixture = saveBeforeNumbersLoaded({
            getPhoneNumbersForChannel: () => of([SUPPORT_PHONE]),
            configureWebhook: () => throwError(() => PUBLIC_HTTPS_REFUSAL),
        });

        expect(bannerText(fixture)).toBe(TWILIO_NEEDS_PUBLIC_HTTPS);
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });
});

describe('AddEditChannelDialogComponent Twilio settings sent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it.each<[string, RealtimeChannel | undefined]>([
        ['for a new channel', undefined],
        ['for an edited channel', EDITED_CHANNEL],
    ])('sends no webhook_trigger %s', (_case, channel) => {
        const rowsSent: object[] = [];
        const record: TwilioSave = (row) => {
            rowsSent.push(row);
            return saveAsSent(row);
        };
        const fixture = render(record, { channel, updateTwilioChannel: record });

        submit(fixture);

        expect(rowsSent).toHaveLength(1);
        expect(rowsSent[0]).not.toHaveProperty('webhook_trigger');
    });
});

describe('AddEditChannelDialogComponent public https warning', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function warningText(fixture: ComponentFixture<AddEditChannelDialogComponent>): string | null {
        const warning = (fixture.nativeElement as HTMLElement).querySelector('app-hint-message[role="alert"]');
        return warning ? (warning.textContent ?? '').trim() : null;
    }

    function editedWith(voiceUrlError: string | null): RealtimeChannel {
        return { ...EDITED_CHANNEL, twilio: { ...EDITED_CHANNEL.twilio!, voice_url_error: voiceUrlError } };
    }

    it('shows the public-https warning of the channel being edited', () => {
        const fixture = render(saveAsSent, { channel: editedWith(TWILIO_NEEDS_PUBLIC_HTTPS), voiceUrlError: null });

        expect(warningText(fixture)).toBe(TWILIO_NEEDS_PUBLIC_HTTPS);
    });

    it('shows the warning passed in for a new channel', () => {
        const fixture = render(saveAsSent, { voiceUrlError: TWILIO_NEEDS_PUBLIC_HTTPS });

        expect(warningText(fixture)).toBe(TWILIO_NEEDS_PUBLIC_HTTPS);
    });

    it.each<[string, DialogSetup]>([
        [
            'an edited channel whose own address is fine, whatever was passed in',
            { channel: editedWith(null), voiceUrlError: TWILIO_NEEDS_PUBLIC_HTTPS },
        ],
        ['a new channel with nothing passed in', { voiceUrlError: null }],
    ])('shows no warning for %s', (_case, setup) => {
        const fixture = render(saveAsSent, setup);

        expect(warningText(fixture)).toBeNull();
    });
});
