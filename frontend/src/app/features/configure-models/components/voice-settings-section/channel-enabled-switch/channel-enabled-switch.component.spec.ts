import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { RealtimeChannel } from '@shared/models';

import { ConfigService } from '../../../../../services/config';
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
        realtime_agent_definition: null,
        is_enabled: isEnabled,
        created_by: null,
        created_at: null,
        last_edited_by: null,
        last_edited_at: null,
    };
}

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
        overlay.querySelector<HTMLButtonElement>('.cancel-button button')?.click();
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

    /** The native button a user presses; a click on the `app-button` host fires even while it is disabled. */
    function clickDialogButton(selector: '.confirm-button' | '.cancel-button'): void {
        overlay.querySelector<HTMLButtonElement>(`${selector} button`)!.click();
        fixture.detectChanges();
    }

    it('switches on at once with PATCH { is_enabled: true } and emits the saved channel', () => {
        mount({ isEnabled: false, canSwitch: true });

        press();

        expect(overlay.querySelector('.dialog-container')).toBeNull();
        const request = httpMock.expectOne(CHANNEL_URL);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ id: 8, is_enabled: true });
        request.flush(channel(true));
        fixture.detectChanges();

        expect(emitted).toEqual([channel(true)]);
    });

    it('asks before going offline: cancel sends nothing, confirm sends PATCH { is_enabled: false }', () => {
        mount({ isEnabled: true, canSwitch: true });

        press();
        clickDialogButton('.cancel-button');

        httpMock.expectNone(CHANNEL_URL);
        expect(emitted).toEqual([]);

        press();
        clickDialogButton('.confirm-button');

        const request = httpMock.expectOne(CHANNEL_URL);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ id: 8, is_enabled: false });
        request.flush(channel(false));
        fixture.detectChanges();

        expect(emitted).toEqual([channel(false)]);
    });

    it('sends nothing when the user may not switch', () => {
        mount({ isEnabled: true, canSwitch: false });

        press();

        httpMock.expectNone(CHANNEL_URL);
        expect(overlay.querySelector('.dialog-container')).toBeNull();
    });
});
