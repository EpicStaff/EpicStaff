import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { Observable, of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfigService } from '../../../services/config';
import { BinnedWebhookTrigger, WebhookTriggerModel } from '../../models/webhook-trigger/webhook-trigger.model';
import { WebhookTriggerService } from '../../services/webhook-trigger/webhook-trigger.service';
import { WebhookTriggerSelectComponent } from './webhook-trigger-select.component';

const TRIGGER: WebhookTriggerModel = {
    id: 12,
    path: 'orders',
    is_enabled: true,
};
const INVOICES_TRIGGER: WebhookTriggerModel = {
    id: 13,
    path: 'invoices',
    is_enabled: true,
};
const BINNED: BinnedWebhookTrigger = { id: 40, name: 'old-orders' };

function render(
    canReadWebhooks: boolean,
    triggers: WebhookTriggerModel[] = [TRIGGER, INVOICES_TRIGGER],
    selectedId = TRIGGER.id!,
    binList: Observable<BinnedWebhookTrigger[]> = of([BINNED])
) {
    const list = vi.fn().mockReturnValue(of(triggers));
    const listInRecycleBin = vi.fn().mockReturnValue(binList);
    TestBed.configureTestingModule({
        providers: [
            { provide: PermissionsService, useValue: { can: () => canReadWebhooks } },
            {
                provide: WebhookTriggerService,
                useValue: { list, listInRecycleBin, changed$: new Subject<void>() },
            },
        ],
    });
    const fixture = TestBed.createComponent(WebhookTriggerSelectComponent);
    const onChange = vi.fn();
    fixture.componentInstance.registerOnChange(onChange);
    fixture.componentInstance.writeValue(selectedId);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    const button = element.querySelector<HTMLButtonElement>('.wts__trigger')!;
    return { fixture, component: fixture.componentInstance, list, onChange, button };
}

/** The trigger rows of the open dropdown. */
function listedItems(): HTMLButtonElement[] {
    return Array.from(TestBed.inject(OverlayContainer).getContainerElement().querySelectorAll('.wts__item'));
}

describe('WebhookTriggerSelectComponent', () => {
    it('never lists triggers without Webhooks:Read and shows the current one by id, with no dropdown', () => {
        const { fixture, list, button } = render(false);

        button.click();
        fixture.detectChanges();

        expect(list).not.toHaveBeenCalled();
        expect(button.textContent?.trim()).toBe('Webhook trigger #12');
        expect(button.getAttribute('aria-expanded')).toBe('false');
    });

    it('picks a trigger from the list, but not one whose auth kind is not allowed here', () => {
        const telegramTrigger: WebhookTriggerModel = {
            ...INVOICES_TRIGGER,
            auth: { kind: 'telegram', secret_tail: null, secret_id: null },
        };
        const { fixture, onChange, button } = render(true, [
            TRIGGER,
            telegramTrigger,
            { id: 14, path: 'refunds', is_enabled: true },
        ]);
        fixture.componentRef.setInput('disallowedAuthKinds', ['telegram']);
        fixture.detectChanges();

        button.click();
        fixture.detectChanges();
        listedItems()
            .find((item) => item.textContent?.trim() === 'invoices')!
            .click();
        fixture.detectChanges();

        expect(onChange).not.toHaveBeenCalled();

        listedItems()
            .find((item) => item.textContent?.trim() === 'refunds')!
            .click();
        fixture.detectChanges();

        expect(onChange).toHaveBeenCalledWith(14);
        expect(button.textContent?.trim()).toBe('refunds');
    });

    it('keeps the id of a trigger in the recycle bin instead of clearing it', () => {
        const { onChange, button } = render(true, undefined, BINNED.id);

        expect(onChange).not.toHaveBeenCalled();
        expect(button.textContent?.trim()).toBe('old-orders (in the recycle bin)');
    });

    it('clears an id that is neither live nor in the recycle bin', () => {
        const { fixture, onChange } = render(true, undefined, 99);
        fixture.detectChanges();

        expect(onChange).toHaveBeenCalledWith(null);
    });

    it.each<[string, Observable<BinnedWebhookTrigger[]>]>([
        ['while the recycle bin is being asked', new Subject<BinnedWebhookTrigger[]>()],
        ['when the recycle bin cannot be read', throwError(() => new Error('offline'))],
    ])('keeps the id %s', (_case, binList) => {
        const { onChange, button } = render(true, undefined, BINNED.id, binList);

        expect(onChange).not.toHaveBeenCalled();
        expect(button.textContent?.trim()).toBe(`Webhook trigger #${BINNED.id}`);
    });

    it('lets a trigger picked while the recycle bin is asked win over the late answer', () => {
        const pending = new Subject<BinnedWebhookTrigger[]>();
        const { fixture, component, onChange, button } = render(true, undefined, BINNED.id, pending);

        component.writeValue(TRIGGER.id!);
        pending.next([BINNED]);
        fixture.detectChanges();

        expect(onChange).not.toHaveBeenCalled();
        expect(button.textContent?.trim()).toBe('orders');
    });
});

describe('WebhookTriggerSelectComponent reload', () => {
    it('applies only the newest list when the triggers change twice in a row, cancelling the older load', () => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: PermissionsService, useValue: { can: () => true } },
            ],
        });
        const httpMock = TestBed.inject(HttpTestingController);
        const service = TestBed.inject(WebhookTriggerService);
        const fixture = TestBed.createComponent(WebhookTriggerSelectComponent);
        fixture.componentInstance.writeValue(TRIGGER.id!);
        fixture.detectChanges();
        httpMock.expectOne('/api/webhook-triggers/').flush({ results: [TRIGGER] });
        const resolved: (WebhookTriggerModel | null)[] = [];
        fixture.componentInstance.triggerResolved.subscribe((trigger) => resolved.push(trigger));

        // Switched offline, then changed again before the first reload is answered.
        service.changed$.next();
        service.changed$.next();
        const [older, newer] = httpMock.match('/api/webhook-triggers/');
        newer.flush({ results: [{ ...TRIGGER, is_enabled: false }] });

        expect(older.cancelled).toBe(true);
        expect(resolved).toEqual([{ ...TRIGGER, is_enabled: false }]);
        httpMock.verify();
    });
});

describe('WebhookTriggerSelectComponent create', () => {
    // Esc closes the create dialog with no result: nothing is created, so nothing is picked.
    it('opens the create dialog so Esc closes it, and picks nothing when it closes with nothing', () => {
        const { fixture, onChange, button } = render(true);
        const open = vi
            .spyOn(TestBed.inject(Dialog), 'open')
            .mockReturnValue({ closed: of(undefined) } as unknown as DialogRef<unknown, unknown>);
        button.click();
        fixture.detectChanges();

        TestBed.inject(OverlayContainer)
            .getContainerElement()
            .querySelector<HTMLButtonElement>('[aria-label="Create webhook trigger"]')!
            .click();
        fixture.detectChanges();

        expect(open).toHaveBeenCalledOnce();
        expect(open.mock.calls[0][1]).not.toHaveProperty('disableClose', true);
        expect(onChange).not.toHaveBeenCalled();
        expect(button.textContent?.trim()).toBe('orders');
    });
});
