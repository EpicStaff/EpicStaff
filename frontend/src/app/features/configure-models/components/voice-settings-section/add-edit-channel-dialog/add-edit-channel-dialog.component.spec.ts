import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { CreateTwilioChannelRequest, RealtimeChannel, TwilioChannel } from '@shared/models';
import { RealtimeChannelService, SecretsApiService, TwilioPhoneNumber } from '@shared/services';
import { NEVER, Observable, of, Subject, throwError } from 'rxjs';

import { createFakeDialogRef } from '../../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { AgentDefinitionsApiService } from '../../../../agent-definitions/services/agent-definitions-api.service';
import { AddEditChannelDialogComponent } from './add-edit-channel-dialog.component';

const CREATED_CHANNEL: RealtimeChannel = {
    id: 3,
    name: 'Support line',
    channel_type: 'twilio',
    token: 'channel-token',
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
                detail: 'Changing the secrets referenced here requires the "Use" permission on Secrets.',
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
    getPhoneNumbersForChannel?: PhoneNumberLookup;
    configureWebhook?: () => Observable<unknown>;
}

/**
 * Renders the dialog. For a new channel, creating the channel succeeds, the Twilio settings save answers through
 * `createTwilioChannel`, and updating a channel saved by an earlier attempt stays in flight. For an edited channel,
 * both updates are saved as sent. The phone number lookup and the webhook setup answer through `setup`.
 */
function render(
    createTwilioChannel: TwilioSave,
    { channel, getPhoneNumbersForChannel = () => of([]), configureWebhook = () => of({}) }: DialogSetup = {}
): ComponentFixture<AddEditChannelDialogComponent> {
    TestBed.configureTestingModule({
        providers: [
            {
                provide: DialogRef,
                useValue: createFakeDialogRef() as unknown as DialogRef,
            },
            {
                provide: DIALOG_DATA,
                useValue: channel
                    ? { channel, action: 'update', voiceUrlError: null }
                    : { channel: null, action: 'create', voiceUrlError: null },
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

describe('AddEditChannelDialogComponent phone numbers', () => {
    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        localStorage.clear();
    });
    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    it('asks the server once per dialog and keeps the account and its numbers out of the browser storage', () => {
        const lookup = vi.fn<PhoneNumberLookup>(() => of([SUPPORT_PHONE]));

        const first = render(() => NEVER, { getPhoneNumbersForChannel: lookup }).componentInstance;
        first.onPhoneSelectOpened();
        first.onPhoneSelectOpened();
        TestBed.resetTestingModule();
        const reopened = render(() => NEVER, { getPhoneNumbersForChannel: lookup }).componentInstance;
        reopened.onPhoneSelectOpened();

        expect(lookup).toHaveBeenCalledTimes(2);
        expect(reopened.phoneNumberItems().map((item) => item.value)).toEqual([null, '+15550100']);
        expect(localStorage.length).toBe(0);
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

    it('looks the number up and points its webhook at the channel, then closes', () => {
        const configureWebhook = vi.fn(() => of({}));

        saveBeforeNumbersLoaded({ getPhoneNumbersForChannel: () => of([SUPPORT_PHONE]), configureWebhook });

        expect(configureWebhook).toHaveBeenCalledWith('PN1', 'channel-token');
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });

    it('configures no webhook and stays open when the number is not on the Twilio account', () => {
        const configureWebhook = vi.fn(() => of({}));

        saveBeforeNumbersLoaded({ getPhoneNumbersForChannel: () => of([]), configureWebhook });

        expect(configureWebhook).not.toHaveBeenCalled();
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });

    it.each<[string, DialogSetup, TwilioSave]>([
        ['the Twilio settings save is refused', {}, () => throwError(() => SECRET_USE_REFUSAL)],
        ['the numbers fail to load', { getPhoneNumbersForChannel: () => throwError(() => SERVER_ERROR) }, saveAsSent],
        [
            'Twilio refuses the address',
            {
                getPhoneNumbersForChannel: () => of([SUPPORT_PHONE]),
                configureWebhook: () => throwError(() => PUBLIC_HTTPS_REFUSAL),
            },
            saveAsSent,
        ],
    ])('keeps the dialog open when %s', (_case, setup, createTwilioChannel) => {
        saveBeforeNumbersLoaded(setup, createTwilioChannel);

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

    it('saves and closes, leaving Twilio alone, when the auth token is a secret the user cannot see', () => {
        const configureWebhook = vi.fn(() => of({}));
        const fixture = render(saveAsSent, {
            channel: {
                ...EDITED_CHANNEL,
                twilio: {
                    ...EDITED_CHANNEL.twilio!,
                    auth_token_secret_id: null,
                    reference_names: { auth_token_secret_id: 'Twilio token' },
                },
            },
            configureWebhook,
        });

        submit(fixture);

        expect(configureWebhook).not.toHaveBeenCalled();
        expect(fixture.componentInstance.errorMessage()).toBeNull();
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });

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
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();

        submit(fixture);

        expect(configureWebhook).toHaveBeenCalledWith('PN1', 'channel-token');
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });
});
