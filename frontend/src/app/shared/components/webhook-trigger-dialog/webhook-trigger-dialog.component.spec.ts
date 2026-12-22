import { DIALOG_DATA } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { WebhookTriggerModel } from '@shared/models';
import { Subject } from 'rxjs';

import { ConfigService } from '../../../services/config';
import {
    clickBackdrop,
    closeResults,
    createFakeDialogRef,
    FakeDialogRef,
    pressEscape,
    provideFakeDialogRef,
} from '../dialog-shell/testing/fake-dialog-ref';
import { WebhookTriggerDialogComponent, WebhookTriggerDialogData } from './webhook-trigger-dialog.component';

const TRIGGER_URL = '/api/webhook-triggers/4/';

const TRIGGER: WebhookTriggerModel = {
    id: 4,
    path: 'orders',
    auth: { kind: 'telegram', secret_tail: 'eqwe', secret_id: 7 },
    is_enabled: true,
};

/** The 400 the backend sends when a write would change a secret reference and the caller lacks Secrets "Use". */
const SECRET_USE_REFUSAL = {
    type: 'client_error',
    errors: [
        {
            code: 'invalid',
            detail:
                'Changing the secrets referenced here requires the "Use" permission on ' +
                'Secrets. The existing selection was left unchanged. Ask an organization admin to grant it.',
            attr: 'auth_secret_id',
            context: null,
        },
    ],
};

// jsdom has no ResizeObserver; the overflow directive behind <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface Setup {
    fixture: ComponentFixture<WebhookTriggerDialogComponent>;
    host: HTMLElement;
    httpMock: HttpTestingController;
    dialogRef: FakeDialogRef;
    close: FakeDialogRef['close'];
    keydown: Subject<KeyboardEvent>;
}

/** Renders the dialog for a user without Secrets read: both secret lists answer 403. */
function render(data: WebhookTriggerDialogData): Setup {
    const dialogRef = createFakeDialogRef();
    TestBed.configureTestingModule({
        imports: [WebhookTriggerDialogComponent],
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            provideFakeDialogRef(dialogRef),
            { provide: DIALOG_DATA, useValue: data },
        ],
    });
    const httpMock = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(WebhookTriggerDialogComponent);
    fixture.detectChanges();
    for (const request of httpMock.match((req) => req.url.includes('/secrets/'))) {
        request.flush(
            { type: 'client_error', errors: [{ code: 'unknown', detail: 'forbidden', attr: null, context: null }] },
            { status: 403, statusText: 'Forbidden' }
        );
    }
    fixture.detectChanges();
    return {
        fixture,
        host: fixture.nativeElement as HTMLElement,
        httpMock,
        dialogRef,
        close: dialogRef.close,
        keydown: dialogRef.keydownEvents,
    };
}

function buttons(host: HTMLElement): string[] {
    return Array.from(host.querySelectorAll('footer app-button'), (button) => (button.textContent ?? '').trim());
}

function clickButton(host: HTMLElement, label: string): void {
    const button = Array.from(host.querySelectorAll<HTMLElement>('footer app-button')).find(
        (element) => (element.textContent ?? '').trim() === label
    );
    button!.querySelector('button')!.click();
}

function typeInto(setup: Setup, controlName: string, value: string): void {
    const input = setup.host.querySelector<HTMLInputElement>(`[formcontrolname="${controlName}"] input`)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    setup.fixture.detectChanges();
}

function pick(setup: Setup, controlName: string, name: string): void {
    setup.host.querySelector<HTMLButtonElement>(`app-select[formcontrolname="${controlName}"] .selector__btn`)!.click();
    setup.fixture.detectChanges();
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    const option = Array.from(overlay.querySelectorAll<HTMLButtonElement>('.selector__option')).find(
        (candidate) => candidate.querySelector('.selector__text')?.textContent?.trim() === name
    );
    option!.click();
    setup.fixture.detectChanges();
}

function pressEnter(keydown: Subject<KeyboardEvent>, host: HTMLElement): void {
    const event = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true });
    Object.defineProperty(event, 'target', { value: host });
    keydown.next(event);
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('WebhookTriggerDialogComponent', () => {
    afterEach(() => TestBed.inject(HttpTestingController).verify());

    it('read-only: offers only Cancel, shows no inputs, and saves nothing on Enter', () => {
        const { host, httpMock, close, keydown } = render({ trigger: TRIGGER, readonly: true });

        expect(buttons(host)).toEqual(['Cancel']);
        expect(host.querySelectorAll('.dialog__form input, .dialog__form .selector__btn')).toHaveLength(0);

        pressEnter(keydown, host);

        httpMock.expectNone(TRIGGER_URL);
        expect(close).not.toHaveBeenCalled();
    });

    it('creates a trigger with the path, auth strategy, senders and switched state, and closes with it', () => {
        const setup = render({ trigger: null });
        const saved: WebhookTriggerModel = {
            id: 9,
            path: 'invoices',
            live_url: 'https://epicstaff.example.com/webhooks/invoices',
            auth: { kind: 'webhook', secret_tail: null, secret_id: null },
            is_enabled: false,
        };

        typeInto(setup, 'path', 'invoices');
        pick(setup, 'auth_kind', 'Webhook Node');
        setup.host.querySelector<HTMLInputElement>('.wt-online input[type="checkbox"]')!.click();
        setup.fixture.detectChanges();
        clickButton(setup.host, 'Create');

        const request = setup.httpMock.expectOne('/api/webhook-triggers/');
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toEqual({
            path: 'invoices',
            auth_kind: 'webhook',
            source_mode: 'any',
            allowed_source_cidrs: [],
            is_enabled: false,
        });
        request.flush(saved);
        expect(setup.close).toHaveBeenCalledExactlyOnceWith(saved);
    });

    it('keeps a stored sender mode the app does not write: neither sender field is sent', () => {
        const unrecognisedModeTrigger = {
            ...TRIGGER,
            source_mode: 'unrecognised-mode',
            allowed_source_cidrs: ['203.0.113.7/32'],
        } as unknown as WebhookTriggerModel;
        const setup = render({ trigger: unrecognisedModeTrigger });

        typeInto(setup, 'path', 'orders-v2');
        clickButton(setup.host, 'Save');

        const request = setup.httpMock.expectOne(TRIGGER_URL);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toMatchObject({ path: 'orders-v2' });
        expect(request.request.body).not.toHaveProperty('source_mode');
        expect(request.request.body).not.toHaveProperty('allowed_source_cidrs');
        request.flush(unrecognisedModeTrigger);
    });

    it('saves the trigger when Enter is pressed while editing', () => {
        const { host, httpMock, keydown } = render({ trigger: TRIGGER });

        pressEnter(keydown, host);

        const request = httpMock.expectOne(TRIGGER_URL);
        expect(request.request.method).toBe('PATCH');
        request.flush(TRIGGER);
    });

    describe('allowed senders', () => {
        const LIST_TRIGGER: WebhookTriggerModel = {
            id: 4,
            path: 'orders',
            auth: { kind: 'webhook', secret_tail: 'eqwe', secret_id: 7 },
            source_mode: 'list',
            allowed_source_cidrs: ['203.0.113.7/32', '10.0.0.0/8', 'preset:telegram'],
            is_enabled: true,
        };
        const UNRECOGNISED_MODE_TRIGGER = {
            ...LIST_TRIGGER,
            source_mode: 'unrecognised-mode',
        } as unknown as WebhookTriggerModel;

        function pickSenders(setup: Setup, name: string): void {
            Array.from(setup.host.querySelectorAll<HTMLButtonElement>('.wt-senders .segmented__option'))
                .find((option) => option.textContent?.trim() === name)!
                .click();
            setup.fixture.detectChanges();
        }

        it('sends the same senders, as the form shows them, when an edited list trigger is saved unchanged', () => {
            const setup = render({ trigger: LIST_TRIGGER });

            clickButton(setup.host, 'Save');

            const request = setup.httpMock.expectOne(TRIGGER_URL);
            expect(request.request.body).toMatchObject({
                source_mode: 'list',
                allowed_source_cidrs: ['203.0.113.7', '10.0.0.0/8', 'preset:telegram'],
            });
            request.flush(LIST_TRIGGER);
        });

        it.each<[string, WebhookTriggerModel]>([
            ['a list trigger', LIST_TRIGGER],
            ['a trigger with a stored mode the app does not write', UNRECOGNISED_MODE_TRIGGER],
        ])('sends Any sender with an empty list when %s is switched to it', (_case, trigger) => {
            const setup = render({ trigger });

            pickSenders(setup, 'Any sender');
            clickButton(setup.host, 'Save');

            const request = setup.httpMock.expectOne(TRIGGER_URL);
            expect(request.request.body).toMatchObject({ source_mode: 'any', allowed_source_cidrs: [] });
            request.flush({ ...LIST_TRIGGER, source_mode: 'any', allowed_source_cidrs: [] });
        });
    });

    // Someone may have switched the trigger since the dialog was opened: sending the state it was loaded with would
    // switch it back.
    it.each<[string, boolean, number, Record<string, unknown> | null]>([
        ['sends no state when only another field changed', true, 0, null],
        ['sends no state for an offline trigger when only another field changed', false, 0, null],
        ['takes an online trigger offline when the switch was pressed', true, 1, { is_enabled: false }],
        ['brings an offline trigger back online when the switch was pressed', false, 1, { is_enabled: true }],
        ['sends no state when the switch was pressed and pressed back', false, 2, null],
    ])('%s', (_case, storedState, presses, expectedState) => {
        const setup = render({ trigger: { ...TRIGGER, is_enabled: storedState } });
        typeInto(setup, 'path', 'orders-v2');
        for (let press = 0; press < presses; press++) {
            setup.host.querySelector<HTMLInputElement>('.wt-online input[type="checkbox"]')!.click();
            setup.fixture.detectChanges();
        }

        clickButton(setup.host, 'Save');

        const request = setup.httpMock.expectOne(TRIGGER_URL);
        expect(request.request.body).toHaveProperty('path', 'orders-v2');
        if (expectedState) expect(request.request.body).toMatchObject(expectedState);
        else expect(request.request.body).not.toHaveProperty('is_enabled');
        request.flush(TRIGGER);
    });

    it('stays open with the refusal under its field name when the save is refused', () => {
        const setup = render({ trigger: TRIGGER });

        clickButton(setup.host, 'Save');
        setup.fixture.detectChanges();
        setup.httpMock.expectOne(TRIGGER_URL).flush(SECRET_USE_REFUSAL, { status: 400, statusText: 'Bad Request' });
        setup.fixture.detectChanges();

        expect(setup.host.querySelector('app-error-banner')?.textContent?.trim()).toBe(
            'Auth secret: Changing the secrets referenced here requires the "Use" permission ' +
                'on Secrets. The existing selection was left unchanged. Ask an organization admin to grant it.'
        );
        expect(setup.close).not.toHaveBeenCalled();
    });
});

describe('WebhookTriggerDialogComponent closing', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    // A stray click next to the form must not lose it; Esc is a deliberate close.
    it('closes with nothing saved on Esc and stays open on a backdrop click', () => {
        const setup = render({ trigger: TRIGGER });

        clickBackdrop(setup.dialogRef);
        expect(setup.close).not.toHaveBeenCalled();

        pressEscape(setup.dialogRef);
        expect(closeResults(setup.close)).toEqual([undefined]);
    });
});
