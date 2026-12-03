import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { WebhookTriggerModel } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { ToastService, ToastType } from '../../../services/notifications';
import { WebhookLegacyUrlComponent } from './webhook-legacy-url.component';

const OLD_URL = 'https://epicstaff.example.com/webhooks/invoices';
const UPGRADED_TRIGGER: WebhookTriggerModel = {
    id: 7,
    path: 'invoices',
    provider_type: 'ngrok',
    ngrok_config: null,
    live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
    legacy_url: OLD_URL,
    legacy_path_route: true,
    auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
    is_enabled: true,
};
const OTHER_TRIGGER: WebhookTriggerModel = {
    ...UPGRADED_TRIGGER,
    id: 8,
    path: 'orders',
    legacy_url: 'https://epicstaff.example.com/webhooks/orders',
};
const STOPPED_TRIGGER: WebhookTriggerModel = { ...UPGRADED_TRIGGER, legacy_url: null, legacy_path_route: false };
const STOP_URL = '/api/webhook-triggers/7/stop-legacy-url/';
const NOT_FOUND = {
    type: 'client_error',
    errors: [{ code: 'not_found', detail: 'No WebhookTrigger matches the given query.', attr: null, context: null }],
};
const REGISTRATION_WARNING =
    'Stopping the old URL was saved, but re-registering it with Telegram failed for one or more nodes and will ' +
    'need to be retried: node 12: Telegram answered 401 Unauthorized.';

// jsdom has no ResizeObserver; the overflow directive behind <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Hosts the line as a card does: it shows the stopped trigger it gets back, and has a control of its own. */
@Component({
    imports: [WebhookLegacyUrlComponent],
    template: `
        <button
            #cardAction
            type="button"
        >
            Card action
        </button>
        <app-webhook-legacy-url
            [trigger]="trigger()"
            [canStop]="canStop()"
            [focusAfterStop]="cardAction"
            (stopped)="trigger.set($event)"
        />
    `,
})
class HostComponent {
    readonly trigger = signal<WebhookTriggerModel>(UPGRADED_TRIGGER);
    readonly canStop = signal(true);
}

describe('WebhookLegacyUrlComponent', () => {
    let fixture: ComponentFixture<HostComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
    });

    afterEach(() => {
        httpMock.verify();
        (fixture?.nativeElement as HTMLElement | undefined)?.remove();
        vi.unstubAllGlobals();
    });

    function render(trigger: WebhookTriggerModel, canStop = true): void {
        fixture = TestBed.createComponent(HostComponent);
        fixture.componentInstance.trigger.set(trigger);
        fixture.componentInstance.canStop.set(canStop);
        // Attached, so the focus can be checked.
        document.body.appendChild(fixture.nativeElement);
        fixture.detectChanges();
    }

    function showTrigger(trigger: WebhookTriggerModel): void {
        fixture.componentInstance.trigger.set(trigger);
        fixture.detectChanges();
    }

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function line(): HTMLElement | null {
        return host().querySelector('.legacy-url');
    }

    function lineText(): string {
        return (line()?.textContent ?? '').replace(/\s+/g, ' ').trim();
    }

    function stopButton(): HTMLButtonElement | null {
        return (
            Array.from(host().querySelectorAll<HTMLButtonElement>('app-webhook-legacy-url button')).find(
                (button) => button.textContent?.trim() === 'Stop old URL'
            ) ?? null
        );
    }

    function alertText(): string | null {
        return line()?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
    }

    function pressStop(): void {
        stopButton()!.click();
        fixture.detectChanges();
    }

    function answerConfirmation(choice: 'confirm' | 'cancel'): void {
        overlay.querySelector<HTMLButtonElement>(`.${choice}-button`)!.click();
        fixture.detectChanges();
    }

    function confirmationText(): string {
        return (overlay.textContent ?? '').replace(/\s+/g, ' ');
    }

    function toasts(type: ToastType): string[] {
        let shown: string[] = [];
        TestBed.inject(ToastService)
            .toasts$.subscribe((all) => (shown = all.filter((toast) => toast.type === type).map((t) => t.message)))
            .unsubscribe();
        return shown;
    }

    describe('what it shows', () => {
        it('shows the old URL and Stop while the old route is on', () => {
            render(UPGRADED_TRIGGER);

            expect(lineText()).toContain('Old URL still active');
            expect(lineText()).toContain(OLD_URL);
            expect(stopButton()).not.toBeNull();
        });

        it.each<[string, Partial<WebhookTriggerModel>]>([
            ['a direct trigger, which keeps its addresses', { provider_type: 'direct' }],
            ['an ngrok trigger, whose tunnel is closed', { provider_type: 'ngrok', live_url: null, legacy_url: null }],
        ])('says the old URL is paused, not active, for an offline %s, and still offers Stop', (_case, overrides) => {
            render({ ...UPGRADED_TRIGGER, ...overrides, is_enabled: false });

            expect(lineText()).toContain('Old URL paused while the trigger is offline');
            expect(lineText()).not.toContain('still active');
            expect(stopButton()).not.toBeNull();
        });

        it('says the old URL is still active for an online trigger', () => {
            render({ ...UPGRADED_TRIGGER, is_enabled: true });

            expect(lineText()).toContain('Old URL still active');
            expect(lineText()).not.toContain('paused');
        });

        it.each([true, false])(
            'says the old URL is still active, without an address, while no base URL is known (Stop offered: %s)',
            (canStop) => {
                render({ ...UPGRADED_TRIGGER, live_url: null, legacy_url: null }, canStop);

                expect(lineText()).toContain('Old URL still active');
                expect(lineText()).toContain('The address is not available right now.');
                expect(stopButton() !== null).toBe(canStop);
            }
        );

        it.each<[string, Partial<WebhookTriggerModel>]>([
            ['the old route is off', { legacy_url: null, legacy_path_route: false }],
            // A trigger built in the browser (not yet saved) has no route flag at all.
            ['the trigger has no old route', { legacy_url: undefined, legacy_path_route: undefined }],
        ])('shows nothing when %s', (_case, overrides) => {
            render({ ...UPGRADED_TRIGGER, ...overrides });

            expect(line()).toBeNull();
            expect(stopButton()).toBeNull();
        });
    });

    it.each<[string, WebhookTriggerModel['auth'], string]>([
        [
            'telegram auth',
            { kind: 'telegram', secret_tail: 'a1b2', secret_id: 3 },
            'Senders still using the old URL will get 404. Telegram bots on this trigger, if any, are registered again at the new URL. This cannot be undone.',
        ],
        [
            'no auth',
            null,
            'Senders still using the old URL will get 404. Telegram bots on this trigger, if any, are registered again at the new URL. This cannot be undone.',
        ],
        [
            'webhook auth',
            { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
            'Senders still using the old URL will get 404. This cannot be undone.',
        ],
        [
            'twilio auth',
            { kind: 'twilio', secret_tail: 'a1b2', secret_id: 3 },
            'Senders still using the old URL will get 404. This cannot be undone.',
        ],
    ])('asks with the confirmation text for a trigger with %s', (_case, auth, message) => {
        render({ ...UPGRADED_TRIGGER, auth });

        pressStop();

        expect(confirmationText()).toContain(message);
        if (!message.includes('Telegram')) expect(confirmationText()).not.toContain('Telegram');
        answerConfirmation('cancel');
        httpMock.expectNone(STOP_URL);
    });

    describe('a successful stop', () => {
        it('says the old URL stopped, drops the line and leaves the focus on the host, not the page', () => {
            render(UPGRADED_TRIGGER);
            stopButton()!.focus();

            pressStop();
            answerConfirmation('confirm');
            httpMock.expectOne(STOP_URL).flush(STOPPED_TRIGGER);
            // The answer arrives outside the zone: render it, then run the app's render pass, which moves the focus.
            fixture.detectChanges();
            TestBed.inject(ApplicationRef).tick();

            expect(line()).toBeNull();
            expect(toasts('success')).toEqual(['Old URL stopped.']);
            expect(document.activeElement).not.toBe(document.body);
            expect(document.activeElement?.textContent?.trim()).toBe('Card action');
        });

        it.each<[string, WebhookTriggerModel, string[]]>([
            [
                'warns once, with the server text, when moving the Telegram bots failed',
                { ...STOPPED_TRIGGER, telegram_registration_warning: REGISTRATION_WARNING },
                [REGISTRATION_WARNING],
            ],
            ['shows no warning without one', STOPPED_TRIGGER, []],
        ])('%s', (_case, answer, expectedWarnings) => {
            render(UPGRADED_TRIGGER);

            pressStop();
            answerConfirmation('confirm');
            httpMock.expectOne(STOP_URL).flush(answer);
            fixture.detectChanges();

            expect(toasts('warning')).toEqual(expectedWarnings);
        });
    });

    it('marks Stop disabled while the stop is answered, and a second press sends nothing', () => {
        render(UPGRADED_TRIGGER);

        pressStop();
        answerConfirmation('confirm');
        const request = httpMock.expectOne(STOP_URL);
        expect(stopButton()!.getAttribute('aria-disabled')).toBe('true');

        pressStop();
        expect(confirmationText()).not.toContain('Stop old URL?');
        httpMock.expectNone(STOP_URL);

        request.flush(NOT_FOUND, { status: 404, statusText: 'Not Found' });
        fixture.detectChanges();
        expect(stopButton()!.getAttribute('aria-disabled')).toBeNull();
    });

    describe('a failed stop', () => {
        it('shows the error under its trigger, and not under the next trigger shown', () => {
            render(UPGRADED_TRIGGER);
            pressStop();
            answerConfirmation('confirm');
            httpMock.expectOne(STOP_URL).flush(NOT_FOUND, { status: 404, statusText: 'Not Found' });
            fixture.detectChanges();
            expect(alertText()).toBe('No WebhookTrigger matches the given query.');

            showTrigger(OTHER_TRIGGER);

            expect(lineText()).toContain(OTHER_TRIGGER.legacy_url);
            expect(alertText()).toBeNull();
        });

        it('puts no error under another trigger shown while the stop was answered', () => {
            render(UPGRADED_TRIGGER);
            pressStop();
            answerConfirmation('confirm');
            const request = httpMock.expectOne(STOP_URL);

            showTrigger(OTHER_TRIGGER);
            request.flush(NOT_FOUND, { status: 404, statusText: 'Not Found' });
            fixture.detectChanges();

            expect(alertText()).toBeNull();
        });
    });
});
