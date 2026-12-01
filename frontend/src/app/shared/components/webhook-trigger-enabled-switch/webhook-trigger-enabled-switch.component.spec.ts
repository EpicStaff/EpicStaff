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

// What a host adds (a switch check, the error line) is covered by the node panels' trigger card and Settings card specs.
describe('WebhookTriggerEnabledSwitchComponent', () => {
    const ONLINE: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };

    let fixture: ComponentFixture<WebhookTriggerEnabledSwitchComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;

    function mount(inputs: { canSwitch: boolean; offlineConfirmationNote?: string }): void {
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
        fixture.componentRef.setInput('canSwitch', inputs.canSwitch);
        if (inputs.offlineConfirmationNote !== undefined) {
            fixture.componentRef.setInput('offlineConfirmationNote', inputs.offlineConfirmationNote);
        }
        fixture.detectChanges();
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        overlay.querySelector<HTMLButtonElement>('.cancel-button')?.click();
        fixture.destroy();
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    /** Presses the online switch, which asks before taking the trigger offline. */
    function pressToGoOffline(): HTMLElement {
        host().querySelector<HTMLInputElement>('input[aria-label="invoices online"]')!.click();
        fixture.detectChanges();
        return overlay.querySelector<HTMLElement>('.dialog-message')!;
    }

    it('shows a note with markup in it as plain text in the question asked before going offline', () => {
        mount({ canSwitch: true, offlineConfirmationNote: 'Used by <b>Billing & Ops</b>.' });

        const message = pressToGoOffline();

        expect(message.textContent).toBe(
            'Senders will get 404 until you turn it back on. Used by <b>Billing & Ops</b>.'
        );
        expect(message.querySelector('b')).toBeNull();
    });

    it('asks with the consequence alone when the host adds no note', () => {
        mount({ canSwitch: true });

        expect(pressToGoOffline().textContent).toBe('Senders will get 404 until you turn it back on.');
    });

    async function switchTooltip(): Promise<string | undefined> {
        host().querySelector('input')!.dispatchEvent(new MouseEvent('mouseenter'));
        await new Promise((resolve) => setTimeout(resolve));
        fixture.detectChanges();
        return overlay.querySelector('.mat-mdc-tooltip')?.textContent?.trim();
    }

    it('shows the "Online" label and names the trigger in its tooltip by default', async () => {
        mount({ canSwitch: true });

        expect(host().textContent?.trim()).toBe('Online');
        expect(await switchTooltip()).toBe('invoices online');
    });

    it('can hide the label, which its tooltip then gives with the hint, keeping the name that names the trigger', async () => {
        mount({ canSwitch: true });
        fixture.componentRef.setInput('showLabel', false);
        fixture.componentRef.setInput('hint', 'Applies at once.');
        fixture.detectChanges();

        expect(host().textContent?.trim()).toBe('');
        expect(host().querySelector('input')!.getAttribute('aria-label')).toBe('invoices online');
        expect(await switchTooltip()).toBe('Online. Applies at once.');
    });

    it('says the Update permission on webhook triggers is missing when disabled with no reason given', async () => {
        mount({ canSwitch: false });

        // The disabled switch takes no mouse events, so the pointer enters the element around it.
        host().querySelector('.enabled-switch__tooltip-host')!.dispatchEvent(new MouseEvent('mouseenter'));
        await new Promise((resolve) => setTimeout(resolve));
        fixture.detectChanges();

        expect(overlay.querySelector('.mat-mdc-tooltip')?.textContent?.trim()).toBe(
            "You can't take this trigger online or offline because you don't have the Update permission on webhook triggers."
        );
    });
});
