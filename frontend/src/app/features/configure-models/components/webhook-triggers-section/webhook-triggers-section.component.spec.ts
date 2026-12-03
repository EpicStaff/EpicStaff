import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { ESCAPE } from '@angular/cdk/keycodes';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { provideRouter, Router } from '@angular/router';
import {
    AuthorshipDetailsDialogService,
    ConfirmationDialogService,
    WebhookTriggerDialogComponent,
} from '@shared/components';
import { ActionCode, ResourceCode, WebhookTriggerFlowsResponse, WebhookTriggerModel } from '@shared/models';
import { WebhookTriggerService } from '@shared/services';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastComponent, ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { WebhookTriggersSectionComponent } from './webhook-triggers-section.component';

const TRIGGER: WebhookTriggerModel = {
    id: 4,
    path: 'orders',
    provider_type: 'ngrok',
    ngrok_config: { name: 'Orders tunnel', auth_token_secret_id: null, domain: null, region: 'eu' },
    live_url: null,
    auth: null,
    created_by: { id: 1, display_name: 'Ivan Bohun', avatar_url: null },
    created_at: '2026-03-12T13:28:23Z',
    last_edited_by: { id: 2, display_name: 'Olena Petrenko', avatar_url: null },
    last_edited_at: '2026-03-13T09:00:00Z',
    is_enabled: true,
};

// The model marks the authorship fields optional (it doubles as a form value); one the API left out.
const TRIGGER_WITHOUT_AUTHORSHIP: WebhookTriggerModel = {
    id: 5,
    path: 'legacy',
    provider_type: null,
    ngrok_config: null,
    is_enabled: true,
};

function configure(canWrite: boolean, triggers: WebhookTriggerModel[], open?: ReturnType<typeof vi.fn>): void {
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            { provide: WebhookTriggerService, useValue: { list: () => of(triggers), changed$: new Subject<void>() } },
            { provide: ConfirmationDialogService, useValue: {} },
            { provide: ToastService, useValue: {} },
            { provide: PermissionsService, useValue: { can: () => canWrite } },
            ...(open ? [{ provide: AuthorshipDetailsDialogService, useValue: { open } }] : []),
        ],
    });
}

function render(
    canWrite: boolean,
    triggers: WebhookTriggerModel[] = [TRIGGER]
): {
    fixture: ComponentFixture<WebhookTriggersSectionComponent>;
    overlay: HTMLElement;
    open: ReturnType<typeof vi.fn>;
} {
    const open = vi.fn();
    configure(canWrite, triggers, open);
    const fixture = TestBed.createComponent(WebhookTriggersSectionComponent);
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

describe('WebhookTriggersSectionComponent direct trigger card', () => {
    // A direct trigger has no settings and its live URL is known at once: the server's public address.
    const DIRECT_TRIGGER: WebhookTriggerModel = {
        id: 6,
        path: 'invoices',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: 'https://epicstaff.example.com/webhooks/invoices',
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };

    function cardText(host: HTMLElement, selector: string): string[] {
        return Array.from(host.querySelectorAll(selector), (element) => (element.textContent ?? '').trim());
    }

    it('shows the trigger by its path, with its auth badge and its live URL', () => {
        const { fixture } = render(true, [DIRECT_TRIGGER]);
        const host = fixture.nativeElement as HTMLElement;

        expect(cardText(host, '.trigger-card__name')).toEqual(['invoices']);
        expect(cardText(host, '.trigger-card__badge')).toEqual(['webhook']);
        expect(cardText(host, '.trigger-card__meta-value')).toEqual([
            'https://epicstaff.example.com/webhooks/invoices',
        ]);
    });

    it.each<[string, number, boolean]>([
        ['shows the full name in a tooltip once the name is cut off', 200, true],
        ['shows no tooltip while the name fits', 80, false],
    ])('%s', (_case, nameWidth, tooltipShown) => {
        // The name is measured on the next frame, run below once its sizes are set: jsdom lays nothing out.
        const frames: FrameRequestCallback[] = [];
        vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => frames.push(callback));
        const { fixture } = render(true, [DIRECT_TRIGGER]);
        const name = fixture.debugElement
            .queryAll(By.directive(MatTooltip))
            .find((element) => (element.nativeElement as HTMLElement).textContent?.trim() === 'invoices');
        Object.defineProperty(name?.nativeElement, 'scrollWidth', { configurable: true, value: nameWidth });
        Object.defineProperty(name?.nativeElement, 'clientWidth', { configurable: true, value: 80 });
        frames.forEach((frame) => frame(0));
        const tooltip = name?.injector.get(MatTooltip);

        expect(tooltip?.message).toBe('invoices');
        expect(tooltip?.disabled).toBe(!tooltipShown);
    });

    it.each<[string, Partial<WebhookTriggerModel>, string[]]>([
        ['no badge for any sender', { source_mode: 'any', allowed_source_cidrs: [] }, ['webhook']],
        ['no badge without a mode', {}, ['webhook']],
        [
            'the count of a list, Telegram counted as one',
            { source_mode: 'list', allowed_source_cidrs: ['203.0.113.7/32', '10.0.0.0/8', 'preset:telegram'] },
            ['webhook', '3 allowed senders'],
        ],
        [
            'one allowed sender in the singular',
            { source_mode: 'list', allowed_source_cidrs: ['203.0.113.7/32'] },
            ['webhook', '1 allowed sender'],
        ],
        [
            'Telegram alone as one allowed sender',
            { source_mode: 'list', allowed_source_cidrs: ['preset:telegram'] },
            ['webhook', '1 allowed sender'],
        ],
    ])('shows %s', (_case, senders, badges) => {
        const { fixture } = render(true, [{ ...DIRECT_TRIGGER, ...senders }]);

        expect(cardText(fixture.nativeElement as HTMLElement, '.trigger-card__badge')).toEqual(badges);
    });
});

describe('WebhookTriggersSectionComponent "View details"', () => {
    it('puts the ⋮ button before Edit and Delete', () => {
        const { fixture } = render(true);
        const actions = (fixture.nativeElement as HTMLElement).querySelectorAll('.trigger-card__action');

        expect(Array.from(actions, (action) => action.getAttribute('aria-label'))).toEqual([
            'More actions',
            'Edit Orders tunnel',
            'Delete Orders tunnel',
        ]);
    });

    it('names Edit and Delete after the path shown on the card when the trigger has no tunnel name', () => {
        const { fixture } = render(true, [TRIGGER_WITHOUT_AUTHORSHIP]);
        const actions = (fixture.nativeElement as HTMLElement).querySelectorAll('.trigger-card__action');

        expect(Array.from(actions, (action) => action.getAttribute('aria-label'))).toEqual([
            'More actions',
            'Edit legacy',
            'Delete legacy',
        ]);
    });

    it('offers "View details" to a user who can only read webhook triggers', () => {
        const { fixture, overlay } = render(false);
        const host = fixture.nativeElement as HTMLElement;

        expect(host.querySelectorAll('.trigger-card__action')).toHaveLength(1);
        moreButtons(host)[0].click();
        fixture.detectChanges();

        expect(viewDetailsItem(overlay)?.textContent?.trim()).toBe('View details');
    });

    it('marks the ⋮ button active while its menu is open', () => {
        const { fixture } = render(true);
        const trigger = moreButtons(fixture.nativeElement)[0];

        trigger.click();
        fixture.detectChanges();

        expect(trigger.classList).toContain('trigger-card__action--active');
        expect(trigger.getAttribute('aria-expanded')).toBe('true');
    });

    it('opens "Webhook Trigger Details" with the trigger\'s authorship, closing back to its ⋮ button', () => {
        const { fixture, overlay, open } = render(true);
        const trigger = moreButtons(fixture.nativeElement)[0];

        trigger.click();
        fixture.detectChanges();
        viewDetailsItem(overlay)!.click();
        fixture.detectChanges();

        expect(open).toHaveBeenCalledExactlyOnceWith(
            'Webhook Trigger Details',
            {
                created_by: TRIGGER.created_by,
                created_at: TRIGGER.created_at,
                last_edited_by: TRIGGER.last_edited_by,
                last_edited_at: TRIGGER.last_edited_at,
            },
            trigger
        );
        expect(viewDetailsItem(overlay)).toBeNull();
        expect(trigger.classList).not.toContain('trigger-card__action--active');
    });

    it('opens the details of the row whose ⋮ was chosen, with absent authorship as null', () => {
        const { fixture, overlay, open } = render(true, [TRIGGER, TRIGGER_WITHOUT_AUTHORSHIP]);
        const trigger = moreButtons(fixture.nativeElement)[1];

        trigger.click();
        fixture.detectChanges();
        viewDetailsItem(overlay)!.click();
        fixture.detectChanges();

        expect(open).toHaveBeenCalledExactlyOnceWith(
            'Webhook Trigger Details',
            { created_by: null, created_at: null, last_edited_by: null, last_edited_at: null },
            trigger
        );
    });
});

describe('WebhookTriggersSectionComponent "Edit"', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const FLOWS_URL = `/api/webhook-triggers/${TRIGGER.id}/flows/`;
    const NOT_IN_USE: WebhookTriggerFlowsResponse = { flow_count: 0, flows: [] };
    const IN_USE: WebhookTriggerFlowsResponse = { flow_count: 1, flows: [{ id: 9, name: 'Orders' }] };

    interface EditSetup {
        fixture: ComponentFixture<WebhookTriggersSectionComponent>;
        httpMock: HttpTestingController;
        /** Read by the fake `can()` on every call, so a test can grant Flows:Use between presses. */
        access: { canRunFlows: boolean };
        open: ReturnType<typeof vi.spyOn>;
    }

    function renderForEdit(canRunFlows: boolean, triggers: WebhookTriggerModel[] = [TRIGGER]): EditSetup {
        const access = { canRunFlows };
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: ToastService, useValue: {} },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Flows && action === ActionCode.Use ? access.canRunFlows : true,
                    },
                },
            ],
        });
        const httpMock = TestBed.inject(HttpTestingController);
        const open = vi
            .spyOn(TestBed.inject(Dialog), 'open')
            .mockReturnValue({ closed: of(undefined) } as unknown as DialogRef<unknown, unknown>);
        const fixture = TestBed.createComponent(WebhookTriggersSectionComponent);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: triggers });
        fixture.detectChanges();
        return { fixture, httpMock, access, open };
    }

    afterEach(() => TestBed.inject(HttpTestingController).verify());

    function editButton(fixture: ComponentFixture<WebhookTriggersSectionComponent>): HTMLButtonElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
            '[aria-label="Edit Orders tunnel"]'
        )!;
    }

    function pressEdit(fixture: ComponentFixture<WebhookTriggersSectionComponent>): void {
        editButton(fixture).click();
        fixture.detectChanges();
    }

    function answerUsageCheck({ fixture, httpMock }: EditSetup, usage: WebhookTriggerFlowsResponse = NOT_IN_USE): void {
        httpMock.expectOne(FLOWS_URL).flush(usage);
        fixture.detectChanges();
    }

    function failUsageCheck({ fixture, httpMock }: EditSetup, status: number): void {
        const request = httpMock.expectOne(FLOWS_URL);
        if (status === 0) {
            request.error(new ProgressEvent('error'));
        } else {
            request.flush(
                { type: 'client_error', errors: [{ code: 'unknown', detail: 'failed', attr: null, context: null }] },
                { status, statusText: 'Failed' }
            );
        }
        fixture.detectChanges();
    }

    function expectDialogOpened(
        open: ReturnType<typeof vi.spyOn>,
        readonly: boolean,
        trigger: WebhookTriggerModel = TRIGGER
    ): void {
        expect(open).toHaveBeenCalledExactlyOnceWith(
            WebhookTriggerDialogComponent,
            expect.objectContaining({
                data: { trigger: expect.objectContaining({ path: trigger.path, id: trigger.id }), readonly },
            })
        );
    }

    function expectEditDialogOpened(open: ReturnType<typeof vi.spyOn>, trigger: WebhookTriggerModel = TRIGGER): void {
        expectDialogOpened(open, false, trigger);
    }

    it('keeps Edit visible to a user who can update webhook triggers but not run flows', () => {
        const { fixture } = renderForEdit(false);

        expect(editButton(fixture)).not.toBeNull();
    });

    it('opens the edit dialog straight away for a user who can run flows, without asking which flows use it', () => {
        const { fixture, httpMock, open } = renderForEdit(true);

        pressEdit(fixture);

        expectEditDialogOpened(open);
        httpMock.expectNone(FLOWS_URL);
    });

    it('opens the edit dialog for a user who cannot run flows when no flow uses the trigger', () => {
        const setup = renderForEdit(false);

        pressEdit(setup.fixture);
        expect(setup.open).not.toHaveBeenCalled();
        answerUsageCheck(setup, NOT_IN_USE);

        expectEditDialogOpened(setup.open);
    });

    it('opens the dialog read-only for a user who cannot run flows when a flow uses the trigger', () => {
        const setup = renderForEdit(false);

        pressEdit(setup.fixture);
        answerUsageCheck(setup, IN_USE);

        expectDialogOpened(setup.open, true);
        expect(editButton(setup.fixture).getAttribute('aria-disabled')).toBeNull();
    });

    it('opens no dialog on a 403, which the forbidden interceptor already explained', () => {
        const setup = renderForEdit(false);

        pressEdit(setup.fixture);
        failUsageCheck(setup, 403);

        expect(setup.open).not.toHaveBeenCalled();
        setup.httpMock.expectNone(LIST_URL);
        expect(editButton(setup.fixture).getAttribute('aria-disabled')).toBeNull();
    });

    it('reloads the list instead of opening the edit dialog when the trigger is gone (404)', () => {
        const setup = renderForEdit(false);

        pressEdit(setup.fixture);
        failUsageCheck(setup, 404);
        setup.httpMock.expectOne(LIST_URL).flush({ results: [] });
        setup.fixture.detectChanges();

        expect(setup.open).not.toHaveBeenCalled();
        expect(editButton(setup.fixture)).toBeNull();
    });

    it.each([0, 500, 503])(
        'opens the edit dialog when the check fails with status %i; the backend still guards the save',
        (status) => {
            const setup = renderForEdit(false);

            pressEdit(setup.fixture);
            failUsageCheck(setup, status);

            expectEditDialogOpened(setup.open);
            expect(editButton(setup.fixture).getAttribute('aria-disabled')).toBeNull();
        }
    );

    it('asks only once when Edit is pressed again while the check is running', () => {
        const setup = renderForEdit(false);
        const button = editButton(setup.fixture);

        button.click();
        button.click();
        setup.fixture.detectChanges();

        expect(button.getAttribute('aria-disabled')).toBe('true');
        // expectOne fails if the second press sent a second request.
        answerUsageCheck(setup, NOT_IN_USE);

        expectEditDialogOpened(setup.open);
        expect(button.getAttribute('aria-disabled')).toBeNull();
    });

    it('checks again on the next press, reading the permission at that moment', () => {
        const setup = renderForEdit(false);

        pressEdit(setup.fixture);
        answerUsageCheck(setup, IN_USE);
        expectDialogOpened(setup.open, true);
        setup.open.mockClear();

        setup.access.canRunFlows = true;
        pressEdit(setup.fixture);

        expectEditDialogOpened(setup.open);
        setup.httpMock.expectNone(FLOWS_URL);
    });

    it('drops the check and opens nothing once the section is destroyed while the check is running', () => {
        const { fixture, httpMock, open } = renderForEdit(false);

        pressEdit(fixture);
        const request = httpMock.expectOne(FLOWS_URL);
        fixture.destroy();

        expect(request.cancelled).toBe(true);
        expect(open).not.toHaveBeenCalled();
    });

    it('opens the edit dialog without a check for a trigger that has no id', () => {
        const triggerWithoutId: WebhookTriggerModel = { ...TRIGGER, id: undefined };
        const { fixture, httpMock, open } = renderForEdit(false, [triggerWithoutId]);

        pressEdit(fixture);

        expectEditDialogOpened(open, triggerWithoutId);
        httpMock.expectNone(() => true);
    });
});

describe('WebhookTriggersSectionComponent old URL', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const STOP_URL = '/api/webhook-triggers/7/stop-legacy-url/';
    const OLD_URL = 'https://epicstaff.example.com/webhooks/invoices';
    const UPGRADED_TRIGGER: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
        legacy_url: OLD_URL,
        legacy_path_route: true,
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };
    const STOPPED_TRIGGER: WebhookTriggerModel = { ...UPGRADED_TRIGGER, legacy_url: null, legacy_path_route: false };
    const TELEGRAM_REGISTRATION_WARNING =
        'Stopping the old URL was saved, but re-registering it with Telegram failed for one or more nodes and will ' +
        'need to be retried: node 12: Telegram answered 401 Unauthorized.';

    let fixture: ComponentFixture<WebhookTriggersSectionComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;
    let toasts: ComponentFixture<ToastComponent>;

    function open(triggers: WebhookTriggerModel[], canUpdate = true, canUseFlows = true): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) => {
                            if (resource === ResourceCode.Webhooks && action === ActionCode.Update) return canUpdate;
                            if (resource === ResourceCode.Flows && action === ActionCode.Use) return canUseFlows;
                            return true;
                        },
                    },
                },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        fixture = TestBed.createComponent(WebhookTriggersSectionComponent);
        toasts = TestBed.createComponent(ToastComponent);
        fixture.detectChanges();
        toasts.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: triggers });
        fixture.detectChanges();
    }

    /** The warning toasts on screen, as the app shell's toast area shows them. */
    function warningToasts(): string[] {
        toasts.detectChanges();
        const toastArea = toasts.nativeElement as HTMLElement;
        return Array.from(toastArea.querySelectorAll('.toast-item.warning .toast-message'), (message) =>
            (message.textContent ?? '').trim()
        );
    }

    afterEach(() => httpMock.verify());

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function oldUrlLine(): HTMLElement | null {
        return host().querySelector('.legacy-url');
    }

    function stopButton(): HTMLButtonElement | null {
        return (
            Array.from(host().querySelectorAll<HTMLButtonElement>('button')).find(
                (button) => button.textContent?.trim() === 'Stop old URL'
            ) ?? null
        );
    }

    function pressStop(): void {
        stopButton()!.click();
        fixture.detectChanges();
    }

    function answerConfirmation(choice: 'confirm' | 'cancel'): void {
        overlay.querySelector<HTMLButtonElement>(`.${choice}-button`)!.click();
        fixture.detectChanges();
    }

    it('shows the old URL of an upgraded trigger under its live URL, and nothing for a trigger without one', () => {
        open([UPGRADED_TRIGGER, { ...STOPPED_TRIGGER, id: 8, path: 'orders' }]);

        const cards = host().querySelectorAll('.trigger-card');
        expect(cards[0].textContent).toContain('Old URL still active');
        expect(cards[0].textContent).toContain(OLD_URL);
        expect(cards[1].textContent).not.toContain('Old URL still active');
        expect(cards[1].textContent).not.toContain('Stop old URL');
    });

    it('asks first, then stops the old URL and drops the line', () => {
        open([UPGRADED_TRIGGER]);

        pressStop();
        expect(overlay.textContent).toContain('Stop old URL?');
        expect(overlay.textContent).toContain('Senders still using the old URL will get 404. This cannot be undone.');
        answerConfirmation('confirm');

        const request = httpMock.expectOne(STOP_URL);
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toBeNull();
        request.flush(STOPPED_TRIGGER);
        fixture.detectChanges();

        expect(oldUrlLine()).toBeNull();
        // The list reloads after the change, as after any edit; the server still answers without the old URL.
        httpMock.expectOne(LIST_URL).flush({ results: [STOPPED_TRIGGER] });
        fixture.detectChanges();
        expect(oldUrlLine()).toBeNull();
        expect(host().textContent).toContain(STOPPED_TRIGGER.live_url);
    });

    it.each<[string, WebhookTriggerModel, string[]]>([
        [
            'warns with the server text when moving the Telegram bot to the new URL failed',
            {
                ...STOPPED_TRIGGER,
                auth: { kind: 'telegram', secret_tail: 'a1b2', secret_id: 3 },
                telegram_registration_warning: TELEGRAM_REGISTRATION_WARNING,
            },
            [TELEGRAM_REGISTRATION_WARNING],
        ],
        ['shows no warning when there was nothing to move or it worked', STOPPED_TRIGGER, []],
    ])('%s, and drops the old URL line either way', (_case, answer, expectedWarnings) => {
        open([{ ...UPGRADED_TRIGGER, auth: answer.auth }]);

        pressStop();
        answerConfirmation('confirm');
        httpMock.expectOne(STOP_URL).flush(answer);
        fixture.detectChanges();
        expect(oldUrlLine()).toBeNull();
        // The list reloads after the change; the warning is shown once for the one request, not again on reload.
        httpMock.expectOne(LIST_URL).flush({ results: [STOPPED_TRIGGER] });
        fixture.detectChanges();

        expect(warningToasts()).toEqual(expectedWarnings);
        expect(oldUrlLine()).toBeNull();
    });

    it.each<[string, WebhookTriggerModel['auth'], string]>([
        [
            'a Telegram trigger',
            { kind: 'telegram', secret_tail: 'a1b2', secret_id: 3 },
            'Senders still using the old URL will get 404. Telegram bots on this trigger, if any, are registered again at the new URL. This cannot be undone.',
        ],
        [
            // A trigger without auth may have Telegram nodes, which the backend moves to the new URL as well.
            'a trigger without auth',
            null,
            'Senders still using the old URL will get 404. Telegram bots on this trigger, if any, are registered again at the new URL. This cannot be undone.',
        ],
        [
            'a plain webhook trigger',
            { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
            'Senders still using the old URL will get 404. This cannot be undone.',
        ],
        [
            'a Twilio trigger',
            { kind: 'twilio', secret_tail: 'a1b2', secret_id: 3 },
            'Senders still using the old URL will get 404. This cannot be undone.',
        ],
    ])('asks with the confirmation text for %s', (_label, auth, message) => {
        open([{ ...UPGRADED_TRIGGER, auth }]);

        pressStop();

        // The plain text is not a prefix of the Telegram one, so each case pins its own sentence list.
        const shown = overlay.textContent?.replace(/\s+/g, ' ') ?? '';
        expect(shown).toContain(message);
        if (!message.includes('Telegram')) expect(shown).not.toContain('Telegram');
        answerConfirmation('cancel');
    });

    it('confirms the stop with a success message and leaves the focus on the card, not on the page', () => {
        open([UPGRADED_TRIGGER]);
        document.body.appendChild(fixture.nativeElement);

        stopButton()!.focus();
        pressStop();
        answerConfirmation('confirm');
        httpMock.expectOne(STOP_URL).flush(STOPPED_TRIGGER);
        // The answer arrives outside the zone: render it, then run the app's render pass, which moves the focus.
        fixture.detectChanges();
        TestBed.inject(ApplicationRef).tick();
        httpMock.expectOne(LIST_URL).flush({ results: [STOPPED_TRIGGER] });
        fixture.detectChanges();

        toasts.detectChanges();
        const successToasts = Array.from(
            (toasts.nativeElement as HTMLElement).querySelectorAll('.toast-item.success .toast-message'),
            (message) => (message.textContent ?? '').trim()
        );
        expect(successToasts).toEqual(['Old URL stopped.']);
        expect(document.activeElement).not.toBe(document.body);
        expect(document.activeElement?.getAttribute('aria-label')).toBe('More actions');
        (fixture.nativeElement as HTMLElement).remove();
    });

    describe('for a user who may update webhook triggers but not use flows', () => {
        const FLOWS_URL = '/api/webhook-triggers/7/flows/';

        it('explains instead of asking, and sends no stop, when flows use the trigger', () => {
            open([UPGRADED_TRIGGER], true, false);

            pressStop();
            httpMock.expectOne(FLOWS_URL).flush({ flow_count: 1, flows: [{ id: 3, name: 'Billing' }] });
            fixture.detectChanges();

            expect(overlay.textContent).not.toContain('Stop old URL?');
            httpMock.expectNone(STOP_URL);
            expect(oldUrlLine()?.querySelector('[role="alert"]')?.textContent?.trim()).toBe(
                "You can't stop the old URL because flows use this trigger and you don't have the Use permission on flows."
            );
            expect(oldUrlLine()?.textContent).toContain(OLD_URL);
        });

        it('asks and stops as usual when no flow uses the trigger', () => {
            open([UPGRADED_TRIGGER], true, false);

            pressStop();
            httpMock.expectOne(FLOWS_URL).flush({ flow_count: 0, flows: [] });
            // The answer arrives outside the zone; the confirmation renders on the app's render pass.
            TestBed.inject(ApplicationRef).tick();
            expect(overlay.textContent).toContain('Stop old URL?');
            answerConfirmation('confirm');

            httpMock.expectOne(STOP_URL).flush(STOPPED_TRIGGER);
            fixture.detectChanges();
            httpMock.expectOne(LIST_URL).flush({ results: [STOPPED_TRIGGER] });
            fixture.detectChanges();
            expect(oldUrlLine()).toBeNull();
        });
    });

    it('sends nothing when the confirmation is cancelled', () => {
        open([UPGRADED_TRIGGER]);

        pressStop();
        answerConfirmation('cancel');

        httpMock.expectNone(STOP_URL);
        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
    });

    it('shows the server message and keeps the line when the trigger is gone', () => {
        open([UPGRADED_TRIGGER]);

        pressStop();
        answerConfirmation('confirm');
        httpMock.expectOne(STOP_URL).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'not_found',
                        detail: 'No WebhookTrigger matches the given query.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 404, statusText: 'Not Found' }
        );
        fixture.detectChanges();

        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
        expect(host().querySelector('[role="alert"]')?.textContent?.trim()).toBe(
            'No WebhookTrigger matches the given query.'
        );
        expect(stopButton()!.disabled).toBe(false);
    });

    it('keeps the line and adds no second message for a 403, which the app-wide 403 handling shows', () => {
        open([UPGRADED_TRIGGER]);

        pressStop();
        answerConfirmation('confirm');
        httpMock.expectOne(STOP_URL).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'trigger_nodes_require_use_permission',
                        detail: 'Trigger nodes start flow runs, so editing them requires the Use permission on flows.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 403, statusText: 'Forbidden' }
        );
        fixture.detectChanges();

        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
        expect(host().querySelector('[role="alert"]')).toBeNull();
    });

    it('shows the old URL but no Stop button to a user who cannot edit webhook triggers', () => {
        open([UPGRADED_TRIGGER], false);

        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
        expect(stopButton()).toBeNull();
    });

    it('drops the line once a path rename is saved, which ends the old URL', () => {
        open([UPGRADED_TRIGGER]);
        const renamed: WebhookTriggerModel = { ...STOPPED_TRIGGER, path: 'invoices-v2' };
        vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({
            closed: of(renamed),
        } as unknown as DialogRef<unknown, unknown>);

        (host().querySelector('[aria-label="Edit invoices"]') as HTMLButtonElement).click();
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [renamed] });
        fixture.detectChanges();

        expect(oldUrlLine()).toBeNull();
        expect(host().querySelector('.trigger-card__name')?.textContent?.trim()).toBe('invoices-v2');
    });
});

describe('WebhookTriggersSectionComponent Online / Offline switch', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const DIRECT_TRIGGER: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };
    const NGROK_TRIGGER: WebhookTriggerModel = {
        id: 8,
        path: 'orders',
        provider_type: 'ngrok',
        ngrok_config: { name: 'Orders tunnel', auth_token_secret_id: 9, domain: null, region: 'eu' },
        live_url: 'https://orders.ngrok.example/webhooks/fedcba9876543210fedcba9876543210/orders',
        auth: { kind: 'webhook', secret_tail: 'c3d4', secret_id: 4 },
        is_enabled: true,
    };
    const DIRECT_URL = `/api/webhook-triggers/${DIRECT_TRIGGER.id}/`;
    const DIRECT_FLOWS_URL = `/api/webhook-triggers/${DIRECT_TRIGGER.id}/flows/`;
    const OFFLINE_CONSEQUENCE = 'Senders will get 404 until you turn it back on.';
    const NGROK_CONSEQUENCE = 'Its ngrok tunnel closes and may get a new address when reopened.';

    let fixture: ComponentFixture<WebhookTriggersSectionComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;
    let toasts: ComponentFixture<ToastComponent>;

    function open(triggers: WebhookTriggerModel[], canUpdate = true, canUseFlows = true): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) => {
                            if (resource === ResourceCode.Webhooks && action === ActionCode.Update) return canUpdate;
                            if (resource === ResourceCode.Flows && action === ActionCode.Use) return canUseFlows;
                            return true;
                        },
                    },
                },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        fixture = TestBed.createComponent(WebhookTriggersSectionComponent);
        toasts = TestBed.createComponent(ToastComponent);
        fixture.detectChanges();
        toasts.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: triggers });
        fixture.detectChanges();
    }

    afterEach(() => httpMock.verify());

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function card(name: string): HTMLElement {
        return Array.from(host().querySelectorAll<HTMLElement>('.trigger-card')).find(
            (candidate) => candidate.querySelector('.trigger-card__name')?.textContent?.trim() === name
        )!;
    }

    /** What the status dot in the card header says to a screen reader (its tooltip says the same). */
    function statusDot(name: string): string | null {
        return card(name).querySelector('.trigger-card__header [role="img"]')?.getAttribute('aria-label') ?? null;
    }

    function onlineSwitch(name: string): HTMLInputElement {
        return host().querySelector<HTMLInputElement>(`input[aria-label="${name} online"]`)!;
    }

    function press(name: string): void {
        onlineSwitch(name).click();
        fixture.detectChanges();
    }

    function confirmationText(): string {
        return (overlay.textContent ?? '').replace(/\s+/g, ' ');
    }

    function answerConfirmation(choice: 'confirm' | 'cancel'): void {
        overlay.querySelector<HTMLButtonElement>(`.${choice}-button`)!.click();
        fixture.detectChanges();
    }

    function alertText(name: string): string | null {
        return card(name).querySelector('[role="alert"]')?.textContent?.trim() ?? null;
    }

    /** The answer to the switch, then the list reload the service's change notice starts. */
    function answerSwitch(answer: WebhookTriggerModel, reloaded: WebhookTriggerModel[]): void {
        httpMock.expectOne(DIRECT_URL).flush(answer);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: reloaded });
        fixture.detectChanges();
    }

    function successToasts(): string[] {
        toasts.detectChanges();
        return Array.from(
            (toasts.nativeElement as HTMLElement).querySelectorAll('.toast-item.success .toast-message'),
            (message) => (message.textContent ?? '').trim()
        );
    }

    it('marks each trigger with an Online or Offline status dot, and shows each switch in its stored state', () => {
        open([DIRECT_TRIGGER, { ...NGROK_TRIGGER, is_enabled: false, live_url: null }]);

        expect(statusDot('invoices')).toBe('Online');
        expect(statusDot('Orders tunnel')).toBe('Offline');
        // The dot replaced the text tag: the header no longer spells the state out.
        expect(card('Orders tunnel').querySelector('.trigger-card__header')?.textContent).not.toContain('Offline');
        expect(onlineSwitch('invoices').checked).toBe(true);
        expect(onlineSwitch('Orders tunnel').checked).toBe(false);
    });

    // The status dot says whether it is offline; the label stays the same.
    it.each<[string, boolean]>([
        ['an online', true],
        ['an offline', false],
    ])('labels the address of %s direct trigger "Live URL"', (_case, isEnabled) => {
        open([{ ...DIRECT_TRIGGER, is_enabled: isEnabled }]);

        const labels = Array.from(card('invoices').querySelectorAll('.trigger-card__meta-label'), (label) =>
            label.textContent?.trim()
        );
        expect(labels).toEqual(['Live URL']);
    });

    it('puts the switch, named "Online", on the header row before the ⋮, Edit and Delete buttons', () => {
        open([DIRECT_TRIGGER]);

        const header = card('invoices').querySelector<HTMLElement>('.trigger-card__header')!;
        const controls = Array.from(header.querySelectorAll('input, button'), (control) =>
            control.getAttribute('aria-label')
        );
        expect(controls).toEqual(['invoices online', 'More actions', 'Edit invoices', 'Delete invoices']);
        expect(header.textContent).toContain('Online');
    });

    it('still gives a user who cannot update webhook triggers the disabled switch on the header row, with why', async () => {
        open([DIRECT_TRIGGER], false);
        const header = card('invoices').querySelector<HTMLElement>('.trigger-card__header')!;

        const controls = Array.from(header.querySelectorAll('input, button'), (control) =>
            control.getAttribute('aria-label')
        );
        expect(controls[0]).toBe('invoices online');
        expect(controls).not.toContain('Edit invoices');
        expect(onlineSwitch('invoices').disabled).toBe(true);
        expect(onlineSwitch('invoices').checked).toBe(true);

        header.querySelector('.enabled-switch__tooltip-host')!.dispatchEvent(new MouseEvent('mouseenter'));
        await new Promise((resolve) => setTimeout(resolve));
        fixture.detectChanges();
        expect(overlay.querySelector('.mat-mdc-tooltip')?.textContent?.trim()).toBe(
            "You can't take this trigger online or offline because you don't have the Update permission on webhook triggers."
        );
    });

    it.each<[string, WebhookTriggerModel, string]>([
        ['a direct trigger offline', DIRECT_TRIGGER, OFFLINE_CONSEQUENCE],
        [
            'an ngrok trigger offline, adding that its tunnel closes',
            NGROK_TRIGGER,
            `${OFFLINE_CONSEQUENCE} ${NGROK_CONSEQUENCE}`,
        ],
    ])('asks before taking %s', (_case, trigger, message) => {
        open([trigger]);
        const name = trigger.provider_type === 'ngrok' ? 'Orders tunnel' : 'invoices';

        press(name);

        expect(confirmationText()).toContain('Take this trigger offline?');
        expect(confirmationText()).toContain(message);
        if (trigger.provider_type !== 'ngrok') expect(confirmationText()).not.toContain('ngrok');
        // Still online while the question is open: the switch shows the stored state.
        expect(onlineSwitch(name).checked).toBe(true);
        answerConfirmation('cancel');
    });

    it('takes the trigger offline once confirmed: sends only is_enabled, then shows the badge and says so', () => {
        open([DIRECT_TRIGGER]);
        const offline = { ...DIRECT_TRIGGER, is_enabled: false };

        press('invoices');
        answerConfirmation('confirm');
        const request = httpMock.expectOne(DIRECT_URL);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ is_enabled: false });
        request.flush(offline);
        fixture.detectChanges();

        expect(statusDot('invoices')).toBe('Offline');
        expect(onlineSwitch('invoices').checked).toBe(false);
        expect(successToasts()).toEqual(['invoices is offline.']);
        httpMock.expectOne(LIST_URL).flush({ results: [offline] });
        fixture.detectChanges();
        expect(statusDot('invoices')).toBe('Offline');
    });

    it('sends nothing and stays online when the confirmation is cancelled', () => {
        open([DIRECT_TRIGGER]);

        press('invoices');
        answerConfirmation('cancel');

        httpMock.expectNone(DIRECT_URL);
        expect(onlineSwitch('invoices').checked).toBe(true);
        expect(statusDot('invoices')).toBe('Online');
    });

    it('brings an offline trigger back online without asking', () => {
        const offline = { ...DIRECT_TRIGGER, is_enabled: false };
        open([offline]);

        press('invoices');

        expect(confirmationText()).not.toContain('Take this trigger offline?');
        const request = httpMock.expectOne(DIRECT_URL);
        expect(request.request.body).toEqual({ is_enabled: true });
        request.flush(DIRECT_TRIGGER);
        fixture.detectChanges();
        expect(statusDot('invoices')).toBe('Online');
        expect(onlineSwitch('invoices').checked).toBe(true);
        expect(successToasts()).toEqual(['invoices is online.']);
        httpMock.expectOne(LIST_URL).flush({ results: [DIRECT_TRIGGER] });
    });

    it('sends no second PATCH for a second press while the change is pending, and takes presses again after', () => {
        const offline = { ...DIRECT_TRIGGER, is_enabled: false };
        open([offline]);

        press('invoices');
        press('invoices');

        const requests = httpMock.match(DIRECT_URL);
        expect(requests).toHaveLength(1);
        requests[0].flush(DIRECT_TRIGGER);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [DIRECT_TRIGGER] });
        fixture.detectChanges();
        expect(onlineSwitch('invoices').checked).toBe(true);

        press('invoices');
        expect(confirmationText()).toContain('Take this trigger offline?');
        answerConfirmation('cancel');
    });

    describe('keyboard focus', () => {
        beforeEach(() => open([DIRECT_TRIGGER]));
        afterEach(() => (fixture.nativeElement as HTMLElement).remove());

        function attachAndFocusSwitch(): void {
            document.body.appendChild(fixture.nativeElement);
            onlineSwitch('invoices').focus();
        }

        it('stays on the switch while the confirmed change is pending, and after it is answered', () => {
            attachAndFocusSwitch();

            press('invoices');
            answerConfirmation('confirm');

            expect(document.activeElement).toBe(onlineSwitch('invoices'));
            const offline = { ...DIRECT_TRIGGER, is_enabled: false };
            httpMock.expectOne(DIRECT_URL).flush(offline);
            fixture.detectChanges();
            TestBed.inject(ApplicationRef).tick();
            httpMock.expectOne(LIST_URL).flush({ results: [offline] });
            fixture.detectChanges();
            expect(document.activeElement).toBe(onlineSwitch('invoices'));
        });

        it('stays on the switch when the confirmation is cancelled', () => {
            attachAndFocusSwitch();

            press('invoices');
            answerConfirmation('cancel');
            TestBed.inject(ApplicationRef).tick();

            expect(document.activeElement).not.toBe(document.body);
            expect(document.activeElement).toBe(onlineSwitch('invoices'));
        });

        // A mouse press does not focus a checkbox in every browser (nor in jsdom): the confirmation then has no
        // control to give the focus back to, and the switch takes it.
        it('comes back to the switch once the change is answered, when it had fallen to the page', () => {
            document.body.appendChild(fixture.nativeElement);

            press('invoices');
            answerConfirmation('confirm');
            const offline = { ...DIRECT_TRIGGER, is_enabled: false };
            httpMock.expectOne(DIRECT_URL).flush(offline);
            fixture.detectChanges();
            TestBed.inject(ApplicationRef).tick();
            httpMock.expectOne(LIST_URL).flush({ results: [offline] });
            fixture.detectChanges();

            expect(document.activeElement).toBe(onlineSwitch('invoices'));
        });
    });

    it('shows the server message under the card and keeps the stored state when the switch is refused', () => {
        const offline = { ...DIRECT_TRIGGER, is_enabled: false };
        open([offline]);

        press('invoices');
        httpMock.expectOne(DIRECT_URL).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'not_found',
                        detail: 'No WebhookTrigger matches the given query.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 404, statusText: 'Not Found' }
        );
        fixture.detectChanges();

        expect(alertText('invoices')).toBe('No WebhookTrigger matches the given query.');
        // Under the header, not inside the row of buttons the switch sits in.
        expect(card('invoices').querySelector('.trigger-card__header [role="alert"]')).toBeNull();
        expect(onlineSwitch('invoices').checked).toBe(false);
        expect(statusDot('invoices')).toBe('Offline');
    });

    it('clears an earlier error once the next switch works', () => {
        const offline = { ...DIRECT_TRIGGER, is_enabled: false };
        open([offline]);
        press('invoices');
        httpMock.expectOne(DIRECT_URL).flush(
            {
                type: 'client_error',
                errors: [{ code: 'not_found', detail: 'Not found.', attr: null, context: null }],
            },
            { status: 404, statusText: 'Not Found' }
        );
        fixture.detectChanges();

        press('invoices');
        answerSwitch(DIRECT_TRIGGER, [DIRECT_TRIGGER]);

        expect(alertText('invoices')).toBeNull();
    });

    it('shows the state, but no way to change it, to a user who cannot update webhook triggers', () => {
        open([{ ...DIRECT_TRIGGER, is_enabled: false }], false);

        expect(onlineSwitch('invoices').disabled).toBe(true);
        press('invoices');

        httpMock.expectNone(DIRECT_URL);
        expect(onlineSwitch('invoices').checked).toBe(false);
    });

    it.each<[string, boolean, string | null]>([
        [
            'says why the switch is disabled to a user who cannot update webhook triggers',
            false,
            "You can't take this trigger online or offline because you don't have the Update permission on webhook triggers.",
        ],
        ['adds no reason to a switch the user may use', true, null],
    ])('%s, on hover', async (_case, canUpdate, reason) => {
        open([DIRECT_TRIGGER], canUpdate);

        // The disabled switch takes no mouse events, so the pointer enters the element around it.
        card('invoices').querySelector('.enabled-switch__tooltip-host')!.dispatchEvent(new MouseEvent('mouseenter'));
        // The tooltip opens after its (zero) show delay.
        await new Promise((resolve) => setTimeout(resolve));
        fixture.detectChanges();

        const shown = overlay.querySelector('.mat-mdc-tooltip')?.textContent?.trim() ?? null;
        expect(shown).toBe(reason);
    });

    describe('for a user who may update webhook triggers but not use flows', () => {
        it('explains instead of asking, and sends nothing, when flows use the trigger', () => {
            open([DIRECT_TRIGGER], true, false);

            press('invoices');
            httpMock.expectOne(DIRECT_FLOWS_URL).flush({ flow_count: 1, flows: [{ id: 3, name: 'Billing' }] });
            fixture.detectChanges();

            expect(confirmationText()).not.toContain('Take this trigger offline?');
            httpMock.expectNone(DIRECT_URL);
            expect(alertText('invoices')).toBe(
                "You can't take this trigger online or offline because flows use it and you don't have the Use permission on flows."
            );
            expect(onlineSwitch('invoices').checked).toBe(true);
        });

        it('asks and switches as usual when no flow uses the trigger', () => {
            open([DIRECT_TRIGGER], true, false);

            press('invoices');
            httpMock.expectOne(DIRECT_FLOWS_URL).flush({ flow_count: 0, flows: [] });
            // The answer arrives outside the zone; the confirmation renders on the app's render pass.
            TestBed.inject(ApplicationRef).tick();
            expect(confirmationText()).toContain('Take this trigger offline?');
            answerConfirmation('confirm');

            answerSwitch({ ...DIRECT_TRIGGER, is_enabled: false }, [{ ...DIRECT_TRIGGER, is_enabled: false }]);
            expect(statusDot('invoices')).toBe('Offline');
        });
    });
});

describe('WebhookTriggersSectionComponent copy URL', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const LIVE_URL = 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices';
    const OLD_URL = 'https://epicstaff.example.com/webhooks/invoices';
    const DIRECT_TRIGGER: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: LIVE_URL,
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };
    // An offline ngrok trigger: its tunnel is closed, so it has no address to copy.
    const OFFLINE_NGROK_TRIGGER: WebhookTriggerModel = {
        id: 8,
        path: 'orders',
        provider_type: 'ngrok',
        ngrok_config: { name: 'Orders tunnel', auth_token_secret_id: 9, domain: null, region: 'eu' },
        live_url: null,
        auth: null,
        is_enabled: false,
    };

    let fixture: ComponentFixture<WebhookTriggersSectionComponent>;
    /** The app shell's two toast areas: success toasts show bottom right, errors top right. */
    let toastAreas: Record<'success' | 'error', ComponentFixture<ToastComponent>>;
    let writeText: ReturnType<typeof vi.fn>;

    function open(triggers: WebhookTriggerModel[], canUpdate = true): void {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Webhooks && action !== ActionCode.Read ? canUpdate : true,
                    },
                },
            ],
        });
        const httpMock = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(WebhookTriggersSectionComponent);
        toastAreas = {
            success: TestBed.createComponent(ToastComponent),
            error: TestBed.createComponent(ToastComponent),
        };
        toastAreas.error.componentRef.setInput('position', 'top-right');
        fixture.detectChanges();
        toastAreas.success.detectChanges();
        toastAreas.error.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: triggers });
        fixture.detectChanges();
    }

    beforeEach(() => {
        writeText = vi.fn().mockResolvedValue(undefined);
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    });
    afterEach(() => {
        Reflect.deleteProperty(navigator, 'clipboard');
        TestBed.inject(HttpTestingController).verify();
    });

    function copyButton(label: string): HTMLButtonElement | null {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`);
    }

    function toastMessages(type: 'success' | 'error'): string[] {
        const toastArea = toastAreas[type];
        toastArea.detectChanges();
        return Array.from(
            (toastArea.nativeElement as HTMLElement).querySelectorAll(`.toast-item.${type} .toast-message`),
            (message) => (message.textContent ?? '').trim()
        );
    }

    it('copies exactly the URL the card shows, and says so', async () => {
        open([DIRECT_TRIGGER]);
        const shownUrl = (fixture.nativeElement as HTMLElement).querySelector('.trigger-card__meta-value')?.textContent;

        copyButton('Copy URL of invoices')!.click();

        expect(writeText).toHaveBeenCalledExactlyOnceWith(LIVE_URL);
        expect(shownUrl?.trim()).toBe(LIVE_URL);
        await vi.waitFor(() => expect(toastMessages('success')).toEqual(['Copied to clipboard!']));
    });

    it('copies the kept address of an offline direct trigger', () => {
        open([{ ...DIRECT_TRIGGER, is_enabled: false }]);

        copyButton('Copy URL of invoices')!.click();

        expect(writeText).toHaveBeenCalledExactlyOnceWith(LIVE_URL);
    });

    it('reports a failed copy instead of staying silent', async () => {
        writeText.mockRejectedValue(new DOMException('Write permission denied.', 'NotAllowedError'));
        open([DIRECT_TRIGGER]);

        copyButton('Copy URL of invoices')!.click();

        await vi.waitFor(() => expect(toastMessages('error')).toEqual(['Failed to copy']));
        expect(toastMessages('success')).toEqual([]);
    });

    it('offers no copy button for a trigger without a URL', () => {
        open([OFFLINE_NGROK_TRIGGER]);

        expect(copyButton('Copy URL of Orders tunnel')).toBeNull();
        expect((fixture.nativeElement as HTMLElement).querySelector('app-copy-button')).toBeNull();
    });

    it('offers the copy button to a user who cannot update webhook triggers', () => {
        open([DIRECT_TRIGGER], false);

        expect((fixture.nativeElement as HTMLElement).querySelector('[aria-label="Edit invoices"]')).toBeNull();
        copyButton('Copy URL of invoices')!.click();

        expect(writeText).toHaveBeenCalledExactlyOnceWith(LIVE_URL);
    });

    it('offers no copy button for the old URL of an upgraded trigger', () => {
        open([{ ...DIRECT_TRIGGER, legacy_url: OLD_URL, legacy_path_route: true }]);

        expect((fixture.nativeElement as HTMLElement).textContent).toContain(OLD_URL);
        expect(copyButton('Copy old URL')).toBeFalsy();
        expect(copyButton('Copy URL of invoices')).toBeTruthy();
    });
});

describe('WebhookTriggersSectionComponent ?triggerId= deep link', () => {
    async function openAt(
        url: string,
        canWrite: boolean
    ): Promise<{ open: ReturnType<typeof vi.spyOn>; router: Router }> {
        configure(canWrite, [TRIGGER, TRIGGER_WITHOUT_AUTHORSHIP]);
        const open = vi
            .spyOn(TestBed.inject(Dialog), 'open')
            .mockReturnValue({ closed: of(undefined) } as unknown as DialogRef<unknown, unknown>);
        const router = TestBed.inject(Router);
        await router.navigateByUrl(url);
        const fixture = TestBed.createComponent(WebhookTriggersSectionComponent);
        fixture.detectChanges();
        await fixture.whenStable();
        return { open, router };
    }

    it('opens the trigger as its Edit button does, and drops the param from the URL', async () => {
        const { open, router } = await openAt(`/?triggerId=${TRIGGER.id}`, true);

        expect(open).toHaveBeenCalledExactlyOnceWith(
            WebhookTriggerDialogComponent,
            expect.objectContaining({ data: { trigger: TRIGGER, readonly: false } })
        );
        expect(router.url).toBe('/');
    });

    it.each([
        ['for a viewer who cannot edit webhook triggers', `/?triggerId=${TRIGGER.id}`, false],
        ['for an unknown trigger id', '/?triggerId=999', true],
    ])('opens nothing %s', async (_case, url, canWrite) => {
        const { open } = await openAt(url, canWrite);

        expect(open).not.toHaveBeenCalled();
    });
});

describe('WebhookTriggersSectionComponent "View details" inside the Configure Models dialog', () => {
    function openHostDialog(): { dialog: Dialog; overlay: HTMLElement; tick: () => void } {
        configure(true, [TRIGGER]);
        const dialog = TestBed.inject(Dialog);
        const appRef = TestBed.inject(ApplicationRef);
        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        dialog.open(WebhookTriggersSectionComponent);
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
