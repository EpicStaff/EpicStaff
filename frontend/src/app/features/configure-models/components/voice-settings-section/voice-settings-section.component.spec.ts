import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { ESCAPE } from '@angular/cdk/keycodes';
import { OverlayContainer } from '@angular/cdk/overlay';
import { ApplicationRef } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { AuthorshipDetailsDialogService, ConfirmationDialogService } from '@shared/components';
import { RealtimeChannel, WebhookTriggerModel } from '@shared/models';
import { RealtimeChannelService, WebhookTriggerService } from '@shared/services';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { AgentDefinitionsApiService } from '../../../agent-definitions/services/agent-definitions-api.service';
import { AddEditChannelDialogComponent } from './add-edit-channel-dialog/add-edit-channel-dialog.component';
import { VoiceSettingsSectionComponent } from './voice-settings-section.component';

function channel(id: number, overrides: Partial<RealtimeChannel> = {}): RealtimeChannel {
    return {
        id,
        name: `Support line ${id}`,
        channel_type: 'twilio',
        token: `token-${id}`,
        realtime_agent: null,
        realtime_agent_definition: null,
        is_enabled: true,
        created_by: { id: 1, display_name: 'Ivan Bohun', avatar_url: null },
        created_at: '2026-03-12T13:28:23Z',
        last_edited_by: null,
        last_edited_at: null,
        ...overrides,
    };
}

const CHANNEL = channel(8);

function configure(canWrite: boolean, channels: RealtimeChannel[], open?: ReturnType<typeof vi.fn>): void {
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            {
                provide: RealtimeChannelService,
                useValue: { getChannels: () => of(channels), channelsChanged$: new Subject<void>() },
            },
            { provide: AgentDefinitionsApiService, useValue: { getAgentDefinitions: () => of([]) } },
            { provide: ConfirmationDialogService, useValue: {} },
            { provide: ToastService, useValue: {} },
            { provide: PermissionsService, useValue: { can: () => canWrite } },
            // The cards only show their triggers' URLs; nothing here changes a trigger.
            { provide: WebhookTriggerService, useValue: {} },
            ...(open ? [{ provide: AuthorshipDetailsDialogService, useValue: { open } }] : []),
        ],
    });
}

function render(
    canWrite: boolean,
    channels: RealtimeChannel[] = [CHANNEL]
): {
    fixture: ComponentFixture<VoiceSettingsSectionComponent>;
    overlay: HTMLElement;
    open: ReturnType<typeof vi.fn>;
} {
    const open = vi.fn();
    configure(canWrite, channels, open);
    const fixture = TestBed.createComponent(VoiceSettingsSectionComponent);
    fixture.detectChanges();
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    return { fixture, overlay, open };
}

function moreButtons(host: HTMLElement): HTMLButtonElement[] {
    return Array.from(host.querySelectorAll<HTMLButtonElement>('[aria-label="More actions"]'));
}

function viewDetailsItem(overlay: HTMLElement): HTMLButtonElement | null {
    return overlay.querySelector<HTMLButtonElement>('[role="menuitem"]');
}

/** CDK menus read the legacy `keyCode`, which a synthetic `KeyboardEvent` cannot be constructed with. */
function pressKey(target: HTMLElement, key: string, keyCode: number): KeyboardEvent {
    const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
    Object.defineProperty(event, 'keyCode', { get: () => keyCode });
    target.dispatchEvent(event);
    return event;
}

// jsdom has no ResizeObserver; the overflow directive behind the header's <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('VoiceSettingsSectionComponent Twilio channel card URLs', () => {
    const LIVE_URL = 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/voice';
    const OLD_URL = 'https://epicstaff.example.com/webhooks/voice';

    function twilioChannel(webhookTrigger: WebhookTriggerModel): RealtimeChannel {
        return channel(8, {
            twilio: {
                channel: 8,
                account_sid: 'AC123',
                auth_token_secret_id: null,
                phone_number: '+15550100',
                webhook_trigger: webhookTrigger,
            },
        });
    }

    const TRIGGER: WebhookTriggerModel = {
        id: 4,
        path: 'voice',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: LIVE_URL,
        is_enabled: true,
    };

    it('shows the old URL the channel trigger still answers on, with no Stop button', () => {
        const { fixture } = render(true, [twilioChannel({ ...TRIGGER, legacy_url: OLD_URL, legacy_path_route: true })]);
        const card = (fixture.nativeElement as HTMLElement).querySelector('.channel-card')!;

        expect(card.textContent).toContain(LIVE_URL);
        expect(card.textContent).toContain('Old URL still active');
        expect(card.textContent).toContain(OLD_URL);
        expect(card.textContent).not.toContain('Stop old URL');
    });

    it('shows no old URL line for a trigger without one', () => {
        const { fixture } = render(true, [twilioChannel({ ...TRIGGER, legacy_url: null, legacy_path_route: false })]);

        expect((fixture.nativeElement as HTMLElement).textContent).not.toContain('Old URL still active');
    });

    it('shows the stream URL on the server host, without the trigger path', () => {
        const twilio = twilioChannel({ ...TRIGGER, legacy_url: null });
        const { fixture } = render(true, [twilio]);
        const streamUrl = (fixture.nativeElement as HTMLElement).querySelector('.channel-card__stream-url code')!;

        expect(streamUrl.textContent?.trim()).toBe(`wss://epicstaff.example.com/voice/${twilio.token}/stream`);
    });

    describe('of an offline trigger', () => {
        const CALLS_REFUSED_NOTE = 'This trigger is offline. Calls to the channel are refused until it is back online.';

        function webhookUrlItem(host: HTMLElement): HTMLElement | null {
            return (
                Array.from(host.querySelectorAll<HTMLElement>('.channel-card__meta-item')).find(
                    (item) => item.querySelector('.channel-card__meta-label')?.textContent?.trim() === 'Webhook URL'
                ) ?? null
            );
        }

        function textOf(element: Element | null | undefined): string | undefined {
            return element?.textContent?.replace(/\s+/g, ' ').trim();
        }

        it('shows "Offline" beside the URL a direct trigger keeps, and that calls go on', () => {
            const { fixture } = render(true, [twilioChannel({ ...TRIGGER, is_enabled: false })]);
            const host = fixture.nativeElement as HTMLElement;

            const item = webhookUrlItem(host);
            expect(textOf(item?.querySelector('.channel-card__meta-value'))).toContain(LIVE_URL);
            expect(textOf(item?.querySelector('app-webhook-trigger-offline-tag'))).toBe('Offline');
            expect(textOf(host.querySelector('.channel-card__note'))).toBe(CALLS_REFUSED_NOTE);
        });

        it('shows "Offline" in place of the URL of an ngrok trigger, and that calls stop with its tunnel', () => {
            const { fixture } = render(true, [
                twilioChannel({ ...TRIGGER, provider_type: 'ngrok', live_url: null, is_enabled: false }),
            ]);
            const host = fixture.nativeElement as HTMLElement;

            expect(textOf(webhookUrlItem(host)?.querySelector('.channel-card__meta-value'))).toBe('Offline');
            expect(textOf(host.querySelector('.channel-card__note'))).toBe(CALLS_REFUSED_NOTE);
        });

        it.each<[string, WebhookTriggerModel]>([
            ['a direct', TRIGGER],
            [
                'an ngrok',
                {
                    ...TRIGGER,
                    provider_type: 'ngrok',
                    ngrok_config: { name: 'Voice tunnel', auth_token_secret_id: 9, domain: null, region: 'eu' },
                },
            ],
        ])('marks nothing for %s trigger that is online', (_case, trigger) => {
            const { fixture } = render(true, [twilioChannel(trigger)]);
            const host = fixture.nativeElement as HTMLElement;

            expect(textOf(webhookUrlItem(host)?.querySelector('.channel-card__meta-value'))).toBe(LIVE_URL);
            expect(host.querySelector('app-webhook-trigger-offline-tag')).toBeNull();
            expect(host.querySelector('.channel-card__note')).toBeNull();
        });
    });
});

describe('VoiceSettingsSectionComponent "View details"', () => {
    it('puts the ⋮ button before Edit and Delete', () => {
        const { fixture } = render(true);
        const actions = (fixture.nativeElement as HTMLElement).querySelectorAll('.channel-card__action');

        expect(Array.from(actions, (action) => action.getAttribute('aria-label'))).toEqual([
            'More actions',
            'Edit Support line 8',
            'Delete Support line 8',
        ]);
    });

    it('offers "View details" to a user who can only read voice channels', () => {
        const { fixture, overlay } = render(false);
        const host = fixture.nativeElement as HTMLElement;

        expect(host.querySelectorAll('.channel-card__action')).toHaveLength(1);
        moreButtons(host)[0].click();
        fixture.detectChanges();

        expect(viewDetailsItem(overlay)?.textContent?.trim()).toBe('View details');
    });

    it('marks the ⋮ button active while its menu is open', () => {
        const { fixture } = render(true);
        const trigger = moreButtons(fixture.nativeElement)[0];

        trigger.click();
        fixture.detectChanges();

        expect(trigger.classList).toContain('channel-card__action--active');
        expect(trigger.getAttribute('aria-expanded')).toBe('true');
    });

    it('opens "Channel Details" with the channel of the chosen row, closing back to its ⋮ button', () => {
        const second = channel(9, { created_by: null, created_at: null });
        const { fixture, overlay, open } = render(true, [CHANNEL, second]);
        const trigger = moreButtons(fixture.nativeElement)[1];

        trigger.click();
        fixture.detectChanges();
        viewDetailsItem(overlay)!.click();
        fixture.detectChanges();

        expect(open).toHaveBeenCalledExactlyOnceWith('Channel Details', second, trigger);
        expect(viewDetailsItem(overlay)).toBeNull();
        expect(trigger.classList).not.toContain('channel-card__action--active');
    });
});

describe('VoiceSettingsSectionComponent ?channelId= deep link', () => {
    async function openAt(
        url: string,
        canWrite: boolean
    ): Promise<{ open: ReturnType<typeof vi.spyOn>; router: Router }> {
        configure(canWrite, [channel(7), CHANNEL]);
        const open = vi
            .spyOn(TestBed.inject(Dialog), 'open')
            .mockReturnValue({ closed: of(false) } as unknown as DialogRef<unknown, unknown>);
        const router = TestBed.inject(Router);
        await router.navigateByUrl(url);
        const fixture = TestBed.createComponent(VoiceSettingsSectionComponent);
        fixture.detectChanges();
        await fixture.whenStable();
        return { open, router };
    }

    it('opens the channel as its Edit button does, and drops the param from the URL', async () => {
        const { open, router } = await openAt(`/?channelId=${CHANNEL.id}`, true);

        expect(open).toHaveBeenCalledExactlyOnceWith(
            AddEditChannelDialogComponent,
            expect.objectContaining({ data: { channel: CHANNEL, action: 'update' } })
        );
        expect(router.url).toBe('/');
    });

    it.each([
        ['for a viewer who cannot edit voice channels', `/?channelId=${CHANNEL.id}`, false],
        ['for an unknown channel id', '/?channelId=999', true],
    ])('opens nothing %s', async (_case, url, canWrite) => {
        const { open } = await openAt(url, canWrite);

        expect(open).not.toHaveBeenCalled();
    });
});

describe('VoiceSettingsSectionComponent "View details" inside the Configure Models dialog', () => {
    function openHostDialog(): { dialog: Dialog; overlay: HTMLElement; tick: () => void } {
        configure(true, [CHANNEL]);
        const dialog = TestBed.inject(Dialog);
        const appRef = TestBed.inject(ApplicationRef);
        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        dialog.open(VoiceSettingsSectionComponent);
        appRef.tick();
        return { dialog, overlay, tick: () => appRef.tick() };
    }

    it('closes only the menu on Escape, not the dialog hosting the section', () => {
        const { dialog, overlay, tick } = openHostDialog();
        const trigger = moreButtons(overlay)[0];

        trigger.click();
        tick();
        pressKey(viewDetailsItem(overlay)!, 'Escape', ESCAPE);
        tick();

        expect(viewDetailsItem(overlay)).toBeNull();
        expect(dialog.openDialogs).toHaveLength(1);
        expect(document.activeElement).toBe(trigger);
    });

    it('returns focus to the ⋮ button once the details dialog closes', () => {
        const { dialog, overlay, tick } = openHostDialog();
        const trigger = moreButtons(overlay)[0];

        trigger.click();
        tick();
        viewDetailsItem(overlay)!.click();
        tick();
        expect(dialog.openDialogs).toHaveLength(2);
        expect(trigger.contains(document.activeElement)).toBe(false);

        dialog.openDialogs[1].close();
        tick();

        expect(dialog.openDialogs).toHaveLength(1);
        expect(document.activeElement).toBe(trigger);
    });
});
