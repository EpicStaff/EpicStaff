import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { WebhookTriggerModel } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { WebhookLegacyUrlComponent } from './webhook-legacy-url.component';

const OLD_URL = 'https://epicstaff.example.com/webhooks/invoices';
const UPGRADED_TRIGGER: WebhookTriggerModel = {
    id: 7,
    path: 'invoices',
    live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
    legacy_url: OLD_URL,
    legacy_path_route: true,
    auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
    is_enabled: true,
};
const STOPPED_TRIGGER: WebhookTriggerModel = { ...UPGRADED_TRIGGER, legacy_url: null, legacy_path_route: false };
const STOP_URL = '/api/webhook-triggers/7/stop-legacy-url/';
const NOT_FOUND = {
    type: 'client_error',
    errors: [{ code: 'not_found', detail: 'No WebhookTrigger matches the given query.', attr: null, context: null }],
};

// jsdom has no ResizeObserver; the overflow directive behind <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Hosts the line as a card does: it shows the stopped trigger it gets back. */
@Component({
    imports: [WebhookLegacyUrlComponent],
    template: `
        <app-webhook-legacy-url
            [trigger]="trigger()"
            [canStop]="canStop()"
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
        vi.unstubAllGlobals();
    });

    function render(trigger: WebhookTriggerModel, canStop = true): void {
        fixture = TestBed.createComponent(HostComponent);
        fixture.componentInstance.trigger.set(trigger);
        fixture.componentInstance.canStop.set(canStop);
        fixture.detectChanges();
    }

    function line(): HTMLElement | null {
        return (fixture.nativeElement as HTMLElement).querySelector('.legacy-url');
    }

    function stopButton(): HTMLButtonElement | null {
        return (
            Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
                    'app-webhook-legacy-url button'
                )
            ).find((button) => button.textContent?.trim() === 'Stop old URL') ?? null
        );
    }

    function pressStop(): void {
        stopButton()!.click();
        fixture.detectChanges();
    }

    function answerConfirmation(choice: 'confirm' | 'cancel'): void {
        // The newest dialog, in case a closed one is still detaching.
        [...overlay.querySelectorAll<HTMLButtonElement>(`.${choice}-button`)].at(-1)!.click();
        fixture.detectChanges();
    }

    it('stops the old URL only once confirmed, and drops the line for the stopped trigger it gets back', () => {
        render(UPGRADED_TRIGGER);

        pressStop();
        answerConfirmation('cancel');
        httpMock.expectNone(STOP_URL);

        pressStop();
        answerConfirmation('confirm');
        const request = httpMock.expectOne(STOP_URL);
        expect(request.request.method).toBe('POST');
        request.flush(STOPPED_TRIGGER);
        fixture.detectChanges();

        expect(line()).toBeNull();
    });

    it('sends one stop while the first is answered, and lets a failed stop be tried again', () => {
        render(UPGRADED_TRIGGER);

        pressStop();
        answerConfirmation('confirm');
        const request = httpMock.expectOne(STOP_URL);

        pressStop();
        httpMock.expectNone(STOP_URL);

        request.flush(NOT_FOUND, { status: 404, statusText: 'Not Found' });
        fixture.detectChanges();
        pressStop();
        answerConfirmation('confirm');
        httpMock.expectOne(STOP_URL).flush(STOPPED_TRIGGER);
        fixture.detectChanges();

        expect(line()).toBeNull();
    });

    it('shows the old URL but offers no Stop without the permission to stop it', () => {
        render(UPGRADED_TRIGGER, false);

        expect(line()?.textContent).toContain(OLD_URL);
        expect(stopButton()).toBeNull();
    });
});
