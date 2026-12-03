import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { RealtimeChannel } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../../../services/config';
import { ToastMessage, ToastService } from '../../../../../services/notifications';
import { ChannelEnabledSwitchComponent } from './channel-enabled-switch.component';

/** The confirmation dialog observes its size; jsdom has no ResizeObserver. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function channel(isEnabled: boolean): RealtimeChannel {
    return {
        id: 8,
        name: 'Support line',
        channel_type: 'twilio',
        token: 'token-8',
        realtime_agent: null,
        realtime_agent_definition: null,
        is_enabled: isEnabled,
        created_by: null,
        created_at: null,
        last_edited_by: null,
        last_edited_at: null,
    };
}

// What the card adds (the error line, the card updated after a switch) is covered by the Voice section spec.
describe('ChannelEnabledSwitchComponent', () => {
    const CHANNEL_URL = '/api/realtime-channels/8/';

    let fixture: ComponentFixture<ChannelEnabledSwitchComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;
    let emitted: RealtimeChannel[];

    function mount(inputs: { isEnabled: boolean; canSwitch: boolean }): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        fixture = TestBed.createComponent(ChannelEnabledSwitchComponent);
        fixture.componentRef.setInput('channel', channel(inputs.isEnabled));
        fixture.componentRef.setInput('canSwitch', inputs.canSwitch);
        emitted = [];
        fixture.componentInstance.switched.subscribe((updated) => emitted.push(updated));
        fixture.detectChanges();
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        overlay.querySelector<HTMLButtonElement>('.cancel-button')?.click();
        fixture.destroy();
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    function onlineSwitch(): HTMLInputElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            'input[aria-label="Support line online"]'
        )!;
    }

    function press(): void {
        onlineSwitch().click();
        fixture.detectChanges();
    }

    function clickDialogButton(selector: '.confirm-button' | '.cancel-button'): void {
        overlay.querySelector<HTMLButtonElement>(selector)!.click();
        fixture.detectChanges();
    }

    /** The host shows what the switch emitted, as the Voice section's card does. */
    function showEmitted(): void {
        fixture.componentRef.setInput('channel', emitted[emitted.length - 1]);
        fixture.detectChanges();
    }

    function shownToasts(): Promise<Pick<ToastMessage, 'type' | 'message'>[]> {
        return firstValueFrom(TestBed.inject(ToastService).toasts$).then((toasts) =>
            toasts.map(({ type, message }) => ({ type, message }))
        );
    }

    it('switches on at once: PATCH { is_enabled: true }, then shows online and emits', async () => {
        mount({ isEnabled: false, canSwitch: true });

        press();

        expect(overlay.querySelector('.dialog-container')).toBeNull();
        const request = httpMock.expectOne(CHANNEL_URL);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ id: 8, is_enabled: true });
        // Until the backend answers, the switch shows the stored state.
        expect(onlineSwitch().checked).toBe(false);

        request.flush(channel(true));
        fixture.detectChanges();

        expect(emitted).toEqual([channel(true)]);
        showEmitted();
        expect(onlineSwitch().checked).toBe(true);
        expect(await shownToasts()).toEqual([{ type: 'success', message: 'Support line is online.' }]);
    });

    it('asks before going offline and sends nothing when cancelled', () => {
        mount({ isEnabled: true, canSwitch: true });

        press();

        expect(overlay.querySelector('.dialog-title')?.textContent?.trim()).toBe('Take this channel offline?');
        expect(overlay.querySelector('.dialog-message')?.textContent?.trim()).toBe(
            'Calls to it will be refused until you turn it back on.'
        );
        expect(overlay.querySelector('.confirm-button')?.textContent?.trim()).toBe('Take offline');

        clickDialogButton('.cancel-button');

        httpMock.expectNone(CHANNEL_URL);
        expect(onlineSwitch().checked).toBe(true);
        expect(emitted).toEqual([]);
    });

    it('goes offline after the confirmation: PATCH { is_enabled: false }, then shows offline', async () => {
        mount({ isEnabled: true, canSwitch: true });

        press();
        clickDialogButton('.confirm-button');

        const request = httpMock.expectOne(CHANNEL_URL);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ id: 8, is_enabled: false });
        request.flush(channel(false));
        fixture.detectChanges();

        expect(emitted).toEqual([channel(false)]);
        showEmitted();
        expect(onlineSwitch().checked).toBe(false);
        expect(await shownToasts()).toEqual([{ type: 'success', message: 'Support line is offline.' }]);
    });

    it('keeps the stored state and exposes the server message when the PATCH is refused', async () => {
        mount({ isEnabled: false, canSwitch: true });

        press();
        httpMock.expectOne(CHANNEL_URL).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'invalid',
                        detail: 'This channel has no agent to answer calls.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 400, statusText: 'Bad Request' }
        );
        fixture.detectChanges();

        expect(fixture.componentInstance.errorMessage()).toBe('This channel has no agent to answer calls.');
        expect(onlineSwitch().checked).toBe(false);
        expect(emitted).toEqual([]);
        expect(await shownToasts()).toEqual([]);
    });

    it('is disabled with the permission reason when it cannot switch', async () => {
        mount({ isEnabled: true, canSwitch: false });

        expect(onlineSwitch().disabled).toBe(true);
        press();
        httpMock.expectNone(CHANNEL_URL);
        expect(overlay.querySelector('.dialog-container')).toBeNull();
        expect(onlineSwitch().checked).toBe(true);

        // The disabled switch takes no mouse events, so the pointer enters the element around it.
        (fixture.nativeElement as HTMLElement)
            .querySelector('.enabled-switch__tooltip-host')!
            .dispatchEvent(new MouseEvent('mouseenter'));
        await new Promise((resolve) => setTimeout(resolve));
        fixture.detectChanges();

        expect(overlay.querySelector('.mat-mdc-tooltip')?.textContent?.trim()).toBe(
            "You can't take this channel online or offline because you don't have the Update permission on voice channels."
        );
    });
});
