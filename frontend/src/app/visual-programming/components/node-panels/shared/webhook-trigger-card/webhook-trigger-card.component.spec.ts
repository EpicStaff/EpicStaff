import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { ActionCode, ResourceCode, WebhookTriggerModel } from '@shared/models';

import { ConfigService } from '../../../../../services/config';
import { ToastService } from '../../../../../services/notifications';
import { FLOW_EDITOR_PREVIEW } from '../../../../core/providers/flow-editor-preview.token';
import {
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../../../../utils/testing/permissions.fixture';
import { WebhookTriggerCardComponent } from './webhook-trigger-card.component';

/** The confirmation dialog observes its size; jsdom has no ResizeObserver. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** A trigger node panel as far as the card is concerned: its form, and the trigger it reads back. */
@Component({
    imports: [ReactiveFormsModule, WebhookTriggerCardComponent],
    template: `
        <form [formGroup]="form">
            <app-webhook-trigger-card
                [(trigger)]="trigger"
                [readonly]="readonly()"
                disallowedTriggerMessage="Not supported here."
                (switched)="switched.push($event)"
            />
        </form>
    `,
})
class PanelHostComponent {
    readonly form = new FormGroup({ webhook_trigger: new FormControl<number | null>(null) });
    readonly trigger = signal<WebhookTriggerModel | null>(null);
    readonly readonly = signal(false);
    readonly switched: WebhookTriggerModel[] = [];
}

describe('WebhookTriggerCardComponent', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const TRIGGER_URL = '/api/webhook-triggers/7/';
    const ONLINE: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };
    const OFFLINE: WebhookTriggerModel = { ...ONLINE, is_enabled: false };

    let fixture: ComponentFixture<PanelHostComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;

    interface Access {
        flowActions?: ActionCode[];
        webhookActions?: ActionCode[];
        isPreview?: boolean;
    }

    /** Opens a node linked to `trigger` (none: no trigger picked); the trigger list answers with `listed`. */
    function open(
        trigger: WebhookTriggerModel | null,
        {
            flowActions = FLOW_ACTIONS_WITH_USE,
            webhookActions = [ActionCode.Read, ActionCode.Update],
            isPreview = false,
        }: Access = {},
        listed: WebhookTriggerModel[] = trigger ? [trigger] : []
    ): void {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
                {
                    provide: ToastService,
                    useValue: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() },
                },
            ],
        });
        grantPermissions({ [ResourceCode.Flows]: flowActions, [ResourceCode.Webhooks]: webhookActions });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        fixture = TestBed.createComponent(PanelHostComponent);
        fixture.componentInstance.form.setValue({ webhook_trigger: trigger?.id ?? null });
        fixture.componentInstance.readonly.set(isPreview || !flowActions.includes(ActionCode.Update));
        fixture.detectChanges();
        // Without Webhooks:Read the list is never requested.
        if (webhookActions.includes(ActionCode.Read)) httpMock.expectOne(LIST_URL).flush({ results: listed });
        fixture.detectChanges();
    }

    afterEach(() => {
        overlay.querySelector<HTMLButtonElement>('.cancel-button button')?.click();
        fixture.destroy();
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function triggerField(): HTMLButtonElement {
        return host().querySelector<HTMLButtonElement>('button[aria-expanded]')!;
    }

    function onlineSwitch(): HTMLInputElement {
        return host().querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    }

    function press(): void {
        onlineSwitch().click();
        fixture.detectChanges();
    }

    it('puts the trigger picked from the list in the form', () => {
        const other: WebhookTriggerModel = { ...OFFLINE, id: 8, path: 'orders', live_url: null };
        open(ONLINE, {}, [ONLINE, other]);

        triggerField().click();
        fixture.detectChanges();
        Array.from(overlay.querySelectorAll<HTMLButtonElement>('button'))
            .find((button) => (button.textContent ?? '').trim().startsWith('orders'))!
            .click();
        fixture.detectChanges();

        expect(fixture.componentInstance.form.value.webhook_trigger).toBe(8);
    });

    it('takes the trigger offline only once confirmed, leaving the node unchanged', () => {
        open(ONLINE);

        press();
        overlay.querySelector<HTMLButtonElement>('.cancel-button button')!.click();
        fixture.detectChanges();
        httpMock.expectNone(TRIGGER_URL);

        press();
        overlay.querySelector<HTMLButtonElement>('.confirm-button button')!.click();
        fixture.detectChanges();
        const request = httpMock.expectOne(TRIGGER_URL);
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual({ is_enabled: false });
        request.flush(OFFLINE);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [OFFLINE] });
        fixture.detectChanges();

        expect(onlineSwitch().checked).toBe(false);
        expect(fixture.componentInstance.form.value.webhook_trigger).toBe(7);
        expect(fixture.componentInstance.form.dirty).toBe(false);
    });

    it('brings the trigger back online without asking', () => {
        open(OFFLINE);

        press();

        const request = httpMock.expectOne(TRIGGER_URL);
        expect(request.request.body).toEqual({ is_enabled: true });
        request.flush(ONLINE);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [ONLINE] });
        fixture.detectChanges();

        expect(onlineSwitch().checked).toBe(true);
    });

    it("keeps the trigger's state when the trigger was deleted meanwhile", () => {
        open(OFFLINE);

        press();
        httpMock.expectOne(TRIGGER_URL).flush(
            {
                type: 'client_error',
                errors: [{ code: 'not_found', detail: 'Not found.', attr: null, context: null }],
            },
            { status: 404, statusText: 'Not Found' }
        );
        fixture.detectChanges();

        expect(onlineSwitch().checked).toBe(false);
        expect(fixture.componentInstance.switched).toEqual([]);
    });

    it('keeps the trigger picked meanwhile when a switch of the previous one is answered late', () => {
        const other: WebhookTriggerModel = {
            ...ONLINE,
            id: 8,
            path: 'orders',
            live_url: 'https://epicstaff.example.com/webhooks/fedcba9876543210fedcba9876543210/orders',
        };
        open(OFFLINE, {}, [OFFLINE, other]);
        press();
        const request = httpMock.expectOne(TRIGGER_URL);

        // Another trigger is picked, then the answer about the first one arrives.
        fixture.componentInstance.form.controls.webhook_trigger.setValue(8);
        fixture.detectChanges();
        request.flush(ONLINE);
        fixture.detectChanges();
        // Not even for a moment, before the list reload comes back.
        expect(fixture.componentInstance.trigger()?.id).toBe(8);
        httpMock.expectOne(LIST_URL).flush({ results: [ONLINE, other] });
        fixture.detectChanges();

        expect(fixture.componentInstance.trigger()?.id).toBe(8);
        // The panel still hears of it, e.g. to check what the switch changed.
        expect(fixture.componentInstance.switched).toEqual([ONLINE]);
    });

    it.each<[string, Access]>([
        ['a viewer of the flow', { flowActions: [ActionCode.Read] }],
        ['a version preview', { isPreview: true }],
        ['a user who cannot update webhook triggers', { webhookActions: [ActionCode.Read] }],
        ['a user who may not use flows', { flowActions: FLOW_ACTIONS_WITHOUT_USE }],
    ])('sends nothing when %s presses the switch', (_case, access) => {
        open(ONLINE, access);

        press();

        expect(onlineSwitch().disabled).toBe(true);
        httpMock.expectNone(TRIGGER_URL);
        expect(onlineSwitch().checked).toBe(true);
    });
});
