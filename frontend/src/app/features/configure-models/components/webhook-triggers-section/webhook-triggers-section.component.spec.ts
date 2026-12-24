import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { WebhookTriggerDialogComponent } from '@shared/components';
import { ActionCode, ResourceCode, WebhookTriggerFlowsResponse, WebhookTriggerModel } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { WebhookTriggersSectionComponent } from './webhook-triggers-section.component';

const LIST_URL = '/api/webhook-triggers/';
const TRIGGER_URL = '/api/webhook-triggers/7/';
const FLOWS_URL = '/api/webhook-triggers/7/flows/';
const STOP_URL = '/api/webhook-triggers/7/stop-legacy-url/';

const NOT_IN_USE: WebhookTriggerFlowsResponse = { flow_count: 0, flows: [] };
const IN_USE: WebhookTriggerFlowsResponse = { flow_count: 1, flows: [{ id: 9, name: 'Orders' }] };

const INVOICES_TRIGGER: WebhookTriggerModel = {
    id: 7,
    path: 'invoices',
    live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
    auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
    is_enabled: true,
};
const OFFLINE_TRIGGER: WebhookTriggerModel = { ...INVOICES_TRIGGER, is_enabled: false };
/** A trigger still reachable on its old, path-only URL. */
const UPGRADED_TRIGGER: WebhookTriggerModel = {
    ...INVOICES_TRIGGER,
    legacy_url: 'https://epicstaff.example.com/webhooks/invoices',
    legacy_path_route: true,
};
const TELEGRAM_TRIGGER: WebhookTriggerModel = {
    id: 8,
    path: 'bot',
    live_url: 'https://epicstaff.example.com/webhooks/fedcba9876543210fedcba9876543210/bot',
    auth: { kind: 'telegram', secret_tail: 'c3d4', secret_id: 4 },
    is_enabled: true,
};

// jsdom has no ResizeObserver; the overflow directive behind the header's <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface Permissions {
    /** Flows: Use — without it, editing a trigger that flows use is refused. */
    canUseFlows?: boolean;
    /** Every write action on webhook triggers (create, update, delete). */
    canEditTriggers?: boolean;
}

describe('WebhookTriggersSectionComponent', () => {
    let fixture: ComponentFixture<WebhookTriggersSectionComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;

    function configure({ canUseFlows = true, canEditTriggers = true }: Permissions): void {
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
                            if (resource === ResourceCode.Flows && action === ActionCode.Use) return canUseFlows;
                            if (resource === ResourceCode.Webhooks && action !== ActionCode.Read) {
                                return canEditTriggers;
                            }
                            return true;
                        },
                    },
                },
            ],
        });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
    }

    function createAndLoad(triggers: WebhookTriggerModel[]): void {
        fixture = TestBed.createComponent(WebhookTriggersSectionComponent);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: triggers });
        fixture.detectChanges();
    }

    function open(triggers: WebhookTriggerModel[], permissions: Permissions = {}): void {
        configure(permissions);
        createAndLoad(triggers);
    }

    function spyOnDialog(): ReturnType<typeof vi.spyOn> {
        return vi
            .spyOn(TestBed.inject(Dialog), 'open')
            .mockReturnValue({ closed: of(undefined) } as unknown as DialogRef<unknown, unknown>);
    }

    function click(element: HTMLElement | null | undefined): void {
        element!.click();
        fixture.detectChanges();
    }

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function editButton(): HTMLButtonElement | null {
        return host().querySelector<HTMLButtonElement>('[aria-label="Edit invoices"]');
    }

    function onlineSwitch(): HTMLInputElement | null {
        return host().querySelector<HTMLInputElement>('input[aria-label="invoices online"]');
    }

    function stopButton(): HTMLButtonElement | undefined {
        return Array.from(host().querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => button.textContent?.trim() === 'Stop old URL'
        );
    }

    function rowNames(): string[] {
        return Array.from(host().querySelectorAll('[data-test="webhook-trigger-card-name"]')).map(
            (name) => name.textContent?.trim() ?? ''
        );
    }

    function openMenu(): void {
        click(host().querySelector<HTMLButtonElement>('[data-test="webhook-trigger-card-menu-button"]'));
    }

    function deleteMenuItem(): HTMLButtonElement | null {
        return overlay.querySelector<HTMLButtonElement>('[data-test="webhook-trigger-card-delete-button"]');
    }

    function filterBy(query: string, type: 'webhook' | 'telegram' | null = null): void {
        fixture.componentInstance['searchQuery'].set(query);
        fixture.componentInstance['typeFilter'].set(type);
        fixture.detectChanges();
    }

    function answerConfirmation(choice: 'confirm' | 'cancel'): void {
        click(overlay.querySelector<HTMLButtonElement>(`.${choice}-button`));
    }

    function expectDialogOpened(dialogOpen: ReturnType<typeof vi.spyOn>, readonly: boolean): void {
        expect(dialogOpen).toHaveBeenCalledExactlyOnceWith(
            WebhookTriggerDialogComponent,
            expect.objectContaining({
                data: { trigger: expect.objectContaining({ id: 7, path: 'invoices' }), readonly },
            })
        );
        // The dialog has no Esc of its own: an opener's disableClose would leave Esc doing nothing.
        expect(dialogOpen.mock.calls[0][1]).not.toHaveProperty('disableClose', true);
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    describe('Edit', () => {
        it('opens the edit dialog straight away for a user who can run flows, without asking which flows use it', () => {
            open([INVOICES_TRIGGER]);
            const dialogOpen = spyOnDialog();

            click(editButton());

            httpMock.expectNone(FLOWS_URL);
            expectDialogOpened(dialogOpen, false);
        });

        it.each<[string, WebhookTriggerFlowsResponse, boolean]>([
            ['editable when no flow uses it', NOT_IN_USE, false],
            ['read-only when a flow uses it', IN_USE, true],
        ])('opens the trigger for a user who cannot run flows %s', (_case, usage, readonly) => {
            open([INVOICES_TRIGGER], { canUseFlows: false });
            const dialogOpen = spyOnDialog();

            click(editButton());
            expect(dialogOpen).not.toHaveBeenCalled();
            httpMock.expectOne(FLOWS_URL).flush(usage);
            fixture.detectChanges();

            expectDialogOpened(dialogOpen, readonly);
        });

        it('opens no dialog and reloads nothing on a 403, which the forbidden interceptor already explained', () => {
            open([INVOICES_TRIGGER], { canUseFlows: false });
            const dialogOpen = spyOnDialog();

            click(editButton());
            httpMock.expectOne(FLOWS_URL).flush(
                {
                    type: 'client_error',
                    errors: [{ code: 'permission_denied', detail: 'failed', attr: null, context: null }],
                },
                { status: 403, statusText: 'Forbidden' }
            );
            fixture.detectChanges();

            expect(dialogOpen).not.toHaveBeenCalled();
            httpMock.expectNone(LIST_URL);
        });

        it('reloads the list instead of opening the edit dialog when the trigger is gone (404)', () => {
            open([INVOICES_TRIGGER], { canUseFlows: false });
            const dialogOpen = spyOnDialog();

            click(editButton());
            httpMock.expectOne(FLOWS_URL).flush(
                {
                    type: 'client_error',
                    errors: [{ code: 'not_found', detail: 'failed', attr: null, context: null }],
                },
                { status: 404, statusText: 'Not Found' }
            );
            fixture.detectChanges();
            httpMock.expectOne(LIST_URL).flush({ results: [] });
            fixture.detectChanges();

            expect(dialogOpen).not.toHaveBeenCalled();
            expect(editButton()).toBeNull();
        });

        it('asks only once when Edit is pressed again while the check is running', () => {
            open([INVOICES_TRIGGER], { canUseFlows: false });
            const dialogOpen = spyOnDialog();
            const button = editButton()!;

            button.click();
            button.click();
            fixture.detectChanges();
            // expectOne fails if the second press sent a second request.
            httpMock.expectOne(FLOWS_URL).flush(NOT_IN_USE);
            fixture.detectChanges();

            expectDialogOpened(dialogOpen, false);
        });
    });

    describe('Online / Offline switch', () => {
        it('asks before taking a trigger offline: cancel sends nothing, confirm sends only is_enabled false', () => {
            open([INVOICES_TRIGGER]);

            click(onlineSwitch());
            answerConfirmation('cancel');
            httpMock.expectNone(TRIGGER_URL);

            click(onlineSwitch());
            answerConfirmation('confirm');
            const request = httpMock.expectOne(TRIGGER_URL);
            expect(request.request.method).toBe('PATCH');
            expect(request.request.body).toEqual({ is_enabled: false });
            request.flush(OFFLINE_TRIGGER);
            fixture.detectChanges();
            httpMock.expectOne(LIST_URL).flush({ results: [OFFLINE_TRIGGER] });
        });

        it('brings an offline trigger back online without asking, sending only is_enabled true', () => {
            open([OFFLINE_TRIGGER]);

            click(onlineSwitch());

            expect(overlay.querySelector('.confirm-button')).toBeNull();
            const request = httpMock.expectOne(TRIGGER_URL);
            expect(request.request.method).toBe('PATCH');
            expect(request.request.body).toEqual({ is_enabled: true });
            request.flush(INVOICES_TRIGGER);
            fixture.detectChanges();
            httpMock.expectOne(LIST_URL).flush({ results: [INVOICES_TRIGGER] });
        });

        it('sends no second PATCH for a second press while the change is pending, and takes presses again after', () => {
            open([OFFLINE_TRIGGER]);

            click(onlineSwitch());
            click(onlineSwitch());

            const requests = httpMock.match(TRIGGER_URL);
            expect(requests).toHaveLength(1);
            requests[0].flush(INVOICES_TRIGGER);
            fixture.detectChanges();
            httpMock.expectOne(LIST_URL).flush({ results: [INVOICES_TRIGGER] });
            fixture.detectChanges();

            click(onlineSwitch());
            answerConfirmation('confirm');
            httpMock.expectOne(TRIGGER_URL).flush(OFFLINE_TRIGGER);
            fixture.detectChanges();
            httpMock.expectOne(LIST_URL).flush({ results: [OFFLINE_TRIGGER] });
        });
    });

    it('stops the old URL only after confirmation', () => {
        const stopped: WebhookTriggerModel = { ...UPGRADED_TRIGGER, legacy_url: null, legacy_path_route: false };
        open([UPGRADED_TRIGGER]);

        click(stopButton());
        httpMock.expectNone(STOP_URL);
        answerConfirmation('confirm');

        const request = httpMock.expectOne(STOP_URL);
        expect(request.request.method).toBe('POST');
        request.flush(stopped);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [stopped] });
        fixture.detectChanges();
        expect(host().querySelector('.legacy-banner')).toBeNull();
    });

    it.each<[string, () => HTMLElement | null | undefined, string]>([
        ['the online switch', () => onlineSwitch(), TRIGGER_URL],
        ['"Stop old URL"', () => stopButton(), STOP_URL],
    ])(
        'refuses %s without asking for a user who may update triggers but not use flows, when flows use the trigger',
        (_control, control, url) => {
            open([UPGRADED_TRIGGER], { canUseFlows: false });

            click(control());
            httpMock.expectOne(FLOWS_URL).flush(IN_USE);
            fixture.detectChanges();

            expect(overlay.querySelector('.confirm-button')).toBeNull();
            httpMock.expectNone(url);
        }
    );

    it('gives a user who cannot edit webhook triggers no Edit, Delete or Stop, and a switch that sends nothing', () => {
        open([UPGRADED_TRIGGER], { canEditTriggers: false });

        expect(editButton()).toBeNull();
        openMenu();
        expect(deleteMenuItem()).toBeNull();
        expect(stopButton()).toBeUndefined();
        expect(onlineSwitch()!.disabled).toBe(true);

        click(onlineSwitch());

        httpMock.expectNone(TRIGGER_URL);
        expect(overlay.querySelector('.confirm-button')).toBeNull();
    });

    describe('?triggerId= deep link', () => {
        async function openAt(url: string, permissions: Permissions): Promise<ReturnType<typeof vi.spyOn>> {
            configure(permissions);
            const dialogOpen = spyOnDialog();
            await TestBed.inject(Router).navigateByUrl(url);
            createAndLoad([INVOICES_TRIGGER]);
            await fixture.whenStable();
            return dialogOpen;
        }

        it('opens the trigger as its Edit button does, and drops the param from the URL', async () => {
            const dialogOpen = await openAt('/?triggerId=7', {});

            expectDialogOpened(dialogOpen, false);
            expect(TestBed.inject(Router).url).toBe('/');
        });

        it.each<[string, string, Permissions]>([
            ['for a viewer who cannot edit webhook triggers', '/?triggerId=7', { canEditTriggers: false }],
            ['for an unknown trigger id', '/?triggerId=999', {}],
        ])('opens nothing %s', async (_case, url, permissions) => {
            const dialogOpen = await openAt(url, permissions);

            expect(dialogOpen).not.toHaveBeenCalled();
        });
    });

    describe('Delete', () => {
        it('is in the ⋮ menu and moves the trigger to the recycle bin after confirmation', () => {
            open([INVOICES_TRIGGER, TELEGRAM_TRIGGER]);

            openMenu();
            click(deleteMenuItem());
            httpMock.expectNone(TRIGGER_URL);
            answerConfirmation('confirm');

            const request = httpMock.expectOne(TRIGGER_URL);
            expect(request.request.method).toBe('DELETE');
            request.flush(null);
            fixture.detectChanges();
            httpMock.expectOne(LIST_URL).flush({ results: [TELEGRAM_TRIGGER] });
            fixture.detectChanges();

            expect(rowNames()).toEqual(['bot']);
        });
    });

    describe('Search and type filter', () => {
        it('finds triggers by name and by live URL', () => {
            open([INVOICES_TRIGGER, TELEGRAM_TRIGGER]);

            filterBy('INVO');
            expect(rowNames()).toEqual(['invoices']);

            filterBy('fedcba98');
            expect(rowNames()).toEqual(['bot']);
        });

        it('shows only triggers of the picked type', () => {
            open([INVOICES_TRIGGER, TELEGRAM_TRIGGER]);

            filterBy('', 'telegram');
            expect(rowNames()).toEqual(['bot']);

            filterBy('', null);
            expect(rowNames()).toEqual(['invoices', 'bot']);
        });

        it('says so when nothing matches, and keeps the table header', () => {
            open([INVOICES_TRIGGER]);

            filterBy('nothing-like-this');

            expect(rowNames()).toEqual([]);
            expect(host().textContent).toContain('No triggers match your search.');
            expect(host().textContent).not.toContain('No webhook triggers yet');
        });
    });
});
