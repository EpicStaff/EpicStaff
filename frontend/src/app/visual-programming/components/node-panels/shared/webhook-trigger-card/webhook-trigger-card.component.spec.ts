import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { ActionCode, ResourceCode, WebhookTriggerAuthKind, WebhookTriggerModel } from '@shared/models';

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
                [disallowedAuthKinds]="disallowedAuthKinds()"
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
    readonly disallowedAuthKinds = signal<WebhookTriggerAuthKind[]>([]);
    readonly switched: WebhookTriggerModel[] = [];
}

describe('WebhookTriggerCardComponent', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const TRIGGER_URL = '/api/webhook-triggers/7/';
    const LIVE_URL = 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices';
    const ONLINE: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        live_url: LIVE_URL,
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };
    const OFFLINE: WebhookTriggerModel = { ...ONLINE, is_enabled: false };
    const SHARED_TRIGGER_NOTE = 'This applies right away and to everything that uses this trigger, not only this flow.';
    const HINT = 'Applies immediately, to everything that uses this trigger.';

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
        overlay.querySelector<HTMLButtonElement>('.cancel-button')?.click();
        fixture.destroy();
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function text(element: Element | null | undefined): string {
        return (element?.textContent ?? '').replace(/\s+/g, ' ').trim();
    }

    /** The trigger field's button, which the whole first row of the card is. */
    function triggerField(): HTMLButtonElement {
        return host().querySelector<HTMLButtonElement>('button[aria-expanded]')!;
    }

    /** The box around both rows. */
    function card(): HTMLElement {
        return host().querySelector<HTMLElement>('.trigger-card')!;
    }

    function statusDot(): HTMLElement | null {
        return host().querySelector<HTMLElement>('[role="img"]');
    }

    function onlineSwitch(): HTMLInputElement | null {
        return host().querySelector<HTMLInputElement>('input[type="checkbox"]');
    }

    function copyButton(): HTMLButtonElement | null {
        return host().querySelector<HTMLButtonElement>('button[aria-label^="Copy URL of"]');
    }

    function alertText(): string | null {
        const alert = host().querySelector('[role="alert"]');
        return alert ? text(alert) : null;
    }

    function confirmationText(): string {
        return text(overlay);
    }

    function press(): void {
        onlineSwitch()!.click();
        fixture.detectChanges();
    }

    function confirm(): void {
        overlay.querySelector<HTMLButtonElement>('.confirm-button')!.click();
        fixture.detectChanges();
    }

    /** The backend's answer to the switch, then the trigger list that reloads after it. */
    function answerSwitch(answer: WebhookTriggerModel): void {
        httpMock.expectOne(TRIGGER_URL).flush(answer);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [answer] });
        fixture.detectChanges();
    }

    /** The text of the elements an `aria-labelledby` / `aria-describedby` attribute points to, joined (jsdom computes none). */
    function referencedText(element: Element, attribute: 'aria-labelledby' | 'aria-describedby'): string {
        return (element.getAttribute(attribute) ?? '')
            .split(/\s+/)
            .filter((id) => id)
            .map((id) => textAlternative(document.getElementById(id)))
            .join(' ')
            .replace(/\s+/g, ' ')
            .trim();
    }

    /** An element's text as a screen reader takes it for a name: an `aria-label` stands for its element's content. */
    function textAlternative(node: Node | null): string {
        if (node == null) return '';
        if (node.nodeType === Node.TEXT_NODE) return node.textContent ?? '';
        // Comments (Angular's anchors) are not read.
        if (!(node instanceof Element)) return '';
        if (node.getAttribute('aria-hidden') === 'true') return '';
        const label = node.getAttribute('aria-label');
        if (label) return label;
        return Array.from(node.childNodes, textAlternative).join(' ');
    }

    async function tooltipOnHover(element: Element): Promise<string | null> {
        element.dispatchEvent(new MouseEvent('mouseenter'));
        await new Promise((resolve) => setTimeout(resolve));
        fixture.detectChanges();
        return overlay.querySelector('.mat-mdc-tooltip')?.textContent?.trim() ?? null;
    }

    describe('first row: the picked trigger', () => {
        it.each<[string, WebhookTriggerModel, string]>([
            ['online', ONLINE, 'Online'],
            ['offline', OFFLINE, 'Offline'],
        ])('names the %s trigger beside a dot saying its state, with no "Offline" tag', (_case, trigger, state) => {
            open(trigger);

            expect(statusDot()?.getAttribute('aria-label')).toBe(state);
            expect(text(triggerField())).toBe('invoices');
            expect(fixture.componentInstance.trigger()).toEqual(trigger);
        });

        it.each<[string, WebhookTriggerModel | null, string]>([
            ['an online trigger', ONLINE, 'Webhook Trigger Online invoices'],
            ['an offline trigger', OFFLINE, 'Webhook Trigger Offline invoices'],
            ['no trigger', null, 'Webhook Trigger Select a trigger'],
        ])('names the field after its label, then what it shows, for %s', (_case, trigger, name) => {
            open(trigger);
            document.body.appendChild(host());

            expect(referencedText(triggerField(), 'aria-labelledby')).toBe(name);
            host().remove();
        });

        it('shows the warning for a trigger this node does not support below the box, keeping both rows together', () => {
            open(ONLINE);
            fixture.componentInstance.disallowedAuthKinds.set(['webhook']);
            fixture.detectChanges();

            const warning = host().querySelector('[role="alert"]');
            expect(text(warning)).toBe('Not supported here.');
            expect(card().contains(warning)).toBe(false);
            expect(card().children.length).toBe(2);
        });

        it('shows only the field, with no dot and no URL row, while no trigger is picked', () => {
            open(null);

            expect(text(triggerField())).toBe('Select a trigger');
            expect(statusDot()).toBeNull();
            expect(onlineSwitch()).toBeNull();
            expect(copyButton()).toBeNull();
        });

        it('opens the trigger list from a click on the dot as well', () => {
            open(ONLINE);

            statusDot()!.click();
            fixture.detectChanges();

            expect(overlay.querySelector('input[aria-label="Search a trigger"]')).not.toBeNull();
            overlay.querySelector<HTMLElement>('.cdk-overlay-backdrop')?.click();
        });

        // jsdom does not match `:hover` / `:focus-within` and cannot resolve the accent border (a CSS variable), so the
        // card's state classes, which switch its hover/focus accent off and keep it on while the list is open, are
        // what these assert.
        it.each<[string, Access, boolean]>([
            ['an editor', {}, false],
            ['a version preview', { isPreview: true }, true],
            ['a viewer of the flow', { flowActions: [ActionCode.Read] }, true],
            ['a user who cannot list webhook triggers', { webhookActions: [] }, true],
        ])(
            'lights the card on hover and focus only where the field can be used: %s',
            (_case, access, nonInteractive) => {
                open(ONLINE, access);

                expect(card().classList.contains('trigger-card--non-interactive')).toBe(nonInteractive);
            }
        );

        it('does not light the card on hover and focus while the form control is disabled', () => {
            open(ONLINE);

            fixture.componentInstance.form.controls.webhook_trigger.disable();
            fixture.detectChanges();

            expect(triggerField().disabled).toBe(true);
            expect(card().classList).toContain('trigger-card--non-interactive');
        });

        it('keeps the card lit while the list is open, though the focus is in the list outside the card', () => {
            open(ONLINE);

            triggerField().click();
            fixture.detectChanges();
            expect(triggerField().getAttribute('aria-expanded')).toBe('true');
            expect(card().classList).toContain('trigger-card--open');

            overlay.querySelector<HTMLElement>('.cdk-overlay-backdrop')!.click();
            fixture.detectChanges();
            expect(triggerField().getAttribute('aria-expanded')).toBe('false');
            expect(card().classList).not.toContain('trigger-card--open');
        });

        it('puts the trigger picked from the list in the form, and shows it with its state and URL', () => {
            const other: WebhookTriggerModel = {
                ...OFFLINE,
                id: 8,
                path: 'orders',
                live_url: 'https://epicstaff.example.com/webhooks/fedcba9876543210fedcba9876543210/orders',
            };
            open(ONLINE, {}, [ONLINE, other]);

            triggerField().click();
            fixture.detectChanges();
            Array.from(overlay.querySelectorAll<HTMLButtonElement>('button'))
                .find((button) => text(button).startsWith('orders'))!
                .click();
            fixture.detectChanges();

            expect(fixture.componentInstance.form.value.webhook_trigger).toBe(8);
            expect(text(triggerField())).toBe('orders');
            expect(statusDot()?.getAttribute('aria-label')).toBe('Offline');
            expect(host().textContent).toContain(other.live_url);
        });
    });

    describe('second row: where the trigger is reached', () => {
        let writeText: ReturnType<typeof vi.fn>;

        beforeEach(() => {
            writeText = vi.fn().mockResolvedValue(undefined);
            Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
        });
        afterEach(() => Reflect.deleteProperty(navigator, 'clipboard'));

        it('shows the URL and copies exactly it, saying so', async () => {
            open(ONLINE);

            expect(host().textContent).toContain(LIVE_URL);
            copyButton()!.click();

            expect(writeText).toHaveBeenCalledExactlyOnceWith(LIVE_URL);
            const toast = TestBed.inject(ToastService);
            await vi.waitFor(() =>
                expect(toast.success).toHaveBeenCalledWith('Copied to clipboard!', 3000, 'bottom-right')
            );
        });

        it('shows the whole URL on one line the keyboard can reach, to scroll it sideways when long', () => {
            open(ONLINE);
            document.body.appendChild(host());

            const line = host().querySelector<HTMLElement>('[role="group"][aria-label="Webhook URL"]')!;
            line.focus();

            expect(line.textContent?.trim()).toBe(LIVE_URL);
            expect(document.activeElement).toBe(line);
            host().remove();
        });

        it('names the trigger by its path on the copy button', () => {
            open(ONLINE);

            expect(copyButton()?.getAttribute('aria-label')).toBe('Copy URL of invoices');
        });

        it('keeps the URL of a trigger switched offline, beside a red dot', () => {
            open(OFFLINE);

            expect(host().textContent).toContain(LIVE_URL);
            expect(copyButton()).not.toBeNull();
            expect(statusDot()?.getAttribute('aria-label')).toBe('Offline');
        });

        it.each<[string, WebhookTriggerModel, string]>([
            [
                'an online trigger while no public base URL is known',
                { ...ONLINE, live_url: null },
                'Webhook URL not available.',
            ],
            [
                'a trigger switched offline while no public base URL is known',
                { ...ONLINE, live_url: null, is_enabled: false },
                'Webhook URL not available.',
            ],
        ])('says why there is no URL for %s, with nothing to copy but the switch kept', (_case, trigger, reason) => {
            open(trigger);

            expect(host().textContent).toContain(reason);
            expect(copyButton()).toBeNull();
            expect(onlineSwitch()).not.toBeNull();
        });

        it('shows the switch without an "Online" label or a hint line: its tooltip says both', async () => {
            open(ONLINE);
            document.body.appendChild(host());

            expect(host().textContent).not.toContain('Online');
            expect(host().textContent).not.toContain(HINT);
            expect(await tooltipOnHover(onlineSwitch()!)).toBe(`Online. ${HINT}`);
            await fixture.whenStable();
            expect(referencedText(onlineSwitch()!, 'aria-describedby')).toBe(`Online. ${HINT}`);
            expect(onlineSwitch()!.getAttribute('aria-label')).toBe('invoices online');
            host().remove();
        });
    });

    describe('Online switch', () => {
        it('takes the trigger offline once confirmed, saying it is shared, and shows it offline at once', () => {
            open(ONLINE);
            expect(onlineSwitch()!.checked).toBe(true);

            press();
            expect(confirmationText()).toContain('Take this trigger offline?');
            expect(confirmationText()).toContain(SHARED_TRIGGER_NOTE);
            confirm();
            const request = httpMock.expectOne(TRIGGER_URL);
            expect(request.request.method).toBe('PATCH');
            expect(request.request.body).toEqual({ is_enabled: false });
            request.flush(OFFLINE);
            fixture.detectChanges();

            // Before the list reload comes back.
            expect(onlineSwitch()!.checked).toBe(false);
            expect(statusDot()?.getAttribute('aria-label')).toBe('Offline');
            expect(fixture.componentInstance.switched).toEqual([OFFLINE]);
            httpMock.expectOne(LIST_URL).flush({ results: [OFFLINE] });
        });

        it('sends nothing when going offline is cancelled', () => {
            open(ONLINE);

            press();
            overlay.querySelector<HTMLButtonElement>('.cancel-button')!.click();
            fixture.detectChanges();

            httpMock.expectNone(TRIGGER_URL);
            expect(onlineSwitch()!.checked).toBe(true);
        });

        it('brings the trigger back online without asking', () => {
            open(OFFLINE);

            press();

            expect(confirmationText()).not.toContain('Take this trigger offline?');
            const request = httpMock.expectOne(TRIGGER_URL);
            expect(request.request.body).toEqual({ is_enabled: true });
            request.flush(ONLINE);
            fixture.detectChanges();
            httpMock.expectOne(LIST_URL).flush({ results: [ONLINE] });
            fixture.detectChanges();

            expect(onlineSwitch()!.checked).toBe(true);
            expect(statusDot()?.getAttribute('aria-label')).toBe('Online');
        });

        it("leaves the node's trigger field as it was: the switch changes the trigger, not the flow", () => {
            open(OFFLINE);

            press();
            answerSwitch(ONLINE);

            expect(fixture.componentInstance.form.value.webhook_trigger).toBe(7);
            expect(fixture.componentInstance.form.dirty).toBe(false);
        });

        it("says why under the card, keeping the trigger's state, when the trigger was deleted meanwhile", () => {
            open(OFFLINE);

            press();
            httpMock.expectOne(TRIGGER_URL).flush(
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

            expect(alertText()).toBe('No WebhookTrigger matches the given query.');
            expect(onlineSwitch()!.checked).toBe(false);
            expect(statusDot()?.getAttribute('aria-label')).toBe('Offline');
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
            expect(host().textContent).toContain(other.live_url);
            // The panel still hears of it, e.g. to check what the switch changed.
            expect(fixture.componentInstance.switched).toEqual([ONLINE]);
        });

        it.each<[string, Access, string]>([
            [
                'a viewer of the flow',
                { flowActions: [ActionCode.Read] },
                "You can't take this trigger online or offline because you can only view this flow.",
            ],
            [
                'a user who cannot update webhook triggers',
                { webhookActions: [ActionCode.Read] },
                "You can't take this trigger online or offline because you don't have the Update permission on webhook triggers.",
            ],
            [
                'a user who may not use flows, for whom the trigger node is read-only',
                { flowActions: FLOW_ACTIONS_WITHOUT_USE },
                "You can't take this trigger online or offline because flows use it and you don't have the Use permission on flows.",
            ],
            [
                'a version preview',
                { isPreview: true },
                "You can't take this trigger online or offline in a version preview.",
            ],
        ])(
            'tells %s why the switch is disabled, on hover, and a press sends nothing',
            async (_case, access, reason) => {
                open(ONLINE, access);

                // The disabled switch takes no mouse events, so the pointer enters the element around it.
                const tooltip = await tooltipOnHover(onlineSwitch()!.closest('app-toggle-switch')!.parentElement!);
                expect(onlineSwitch()!.disabled).toBe(true);
                expect(tooltip).toBe(reason);
                // Without a visible line: a screen reader reaching the disabled switch hears the reason too.
                await fixture.whenStable();
                expect(referencedText(onlineSwitch()!, 'aria-describedby')).toBe(reason);
                press();

                httpMock.expectNone(TRIGGER_URL);
                expect(alertText()).toBeNull();
                expect(onlineSwitch()!.checked).toBe(true);
            }
        );
    });
});
