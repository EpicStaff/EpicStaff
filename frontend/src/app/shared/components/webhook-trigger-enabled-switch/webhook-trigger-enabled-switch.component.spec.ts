import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { WebhookTriggerModel } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import { WebhookTriggerEnabledSwitchComponent } from './webhook-trigger-enabled-switch.component';

/** The confirmation dialog observes its size; jsdom has no ResizeObserver. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('WebhookTriggerEnabledSwitchComponent', () => {
    const ONLINE: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };

    let fixture: ComponentFixture<WebhookTriggerEnabledSwitchComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;

    function mount(canSwitch: boolean): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn() } },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        fixture = TestBed.createComponent(WebhookTriggerEnabledSwitchComponent);
        fixture.componentRef.setInput('trigger', ONLINE);
        fixture.componentRef.setInput('canSwitch', canSwitch);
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
            'input[aria-label="invoices online"]'
        )!;
    }

    function answerConfirmation(choice: 'confirm' | 'cancel'): void {
        // The newest dialog, in case a closed one is still detaching.
        [...overlay.querySelectorAll<HTMLButtonElement>(`.${choice}-button`)].at(-1)!.click();
        fixture.detectChanges();
    }

    it('asks before taking the trigger offline: Cancel sends nothing, Confirm sends is_enabled false', () => {
        mount(true);

        onlineSwitch().click();
        fixture.detectChanges();
        answerConfirmation('cancel');
        httpMock.expectNone('/api/webhook-triggers/7/');

        onlineSwitch().click();
        fixture.detectChanges();
        answerConfirmation('confirm');
        const request = httpMock.expectOne('/api/webhook-triggers/7/');
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ is_enabled: false });
        request.flush({ ...ONLINE, is_enabled: false });
    });

    it("shows the host's note in the confirmation as plain text, never as markup", () => {
        mount(true);
        fixture.componentRef.setInput('offlineConfirmationNote', 'Used by <b>Billing & Ops</b>.');
        fixture.detectChanges();

        onlineSwitch().click();
        fixture.detectChanges();

        const message = overlay.querySelector<HTMLElement>('.dialog-message')!;
        expect(message.textContent).toBe(
            'Senders will get 404 until you turn it back on. Used by <b>Billing & Ops</b>.'
        );
        expect(message.querySelector('b')).toBeNull();
    });

    it('cannot be switched without the Update permission on webhook triggers', () => {
        mount(false);

        expect(onlineSwitch().disabled).toBe(true);
    });
});
