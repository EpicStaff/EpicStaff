import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ModelConfigDialogComponent } from '@shared/components';
import { NodeType, SecretUsageNodeDto, SecretUsageResponse } from '@shared/models';

import { ConfigService } from '../../../../services/config';
import { SecretUsageDialogComponent } from './secret-usage-dialog.component';

const API_URL = 'http://api/';
const SECRET_ID = 3;
const FLOW_ID = 7;

function usageOf(nodes: SecretUsageNodeDto[]): SecretUsageResponse {
    return {
        readable_total: 1,
        hidden_total: 0,
        categories: [{ key: 'flows', items: [{ id: FLOW_ID, name: 'Billing', nodes }] }],
    };
}

const TWO_SAME_NAMED_NODES = usageOf([
    { id: 11, node_number: 1, name: 'Fetch', node_type: NodeType.PYTHON, code_field: null },
    { id: 12, node_number: 2, name: 'Fetch', node_type: NodeType.PYTHON, code_field: null },
]);

/** jsdom has no ResizeObserver, which the overflow tooltips rendered here (as in app-select) need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('SecretUsageDialogComponent', () => {
    let fixture: ComponentFixture<SecretUsageDialogComponent>;
    let element: HTMLElement;
    let dialogRef: { close: ReturnType<typeof vi.fn> };

    /** Opens the dialog with its usage request still pending. */
    function create(isRealtimeEnabled = false): void {
        dialogRef = { close: vi.fn() };
        TestBed.configureTestingModule({
            imports: [SecretUsageDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: API_URL, isRealtimeEnabled } },
                { provide: DialogRef, useValue: dialogRef },
                { provide: DIALOG_DATA, useValue: { secretId: SECRET_ID, secretName: 'STRIPE_KEY' } },
            ],
        });
        fixture = TestBed.createComponent(SecretUsageDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    function open(response: SecretUsageResponse, isRealtimeEnabled = false): void {
        create(isRealtimeEnabled);
        TestBed.inject(HttpTestingController).expectOne(`${API_URL}secrets/${SECRET_ID}/usage/`).flush(response);
        fixture.detectChanges();
        element.querySelector<HTMLElement>('.secret-usage-dialog__nodes-toggle')?.click();
        fixture.detectChanges();
    }

    /** The native ✕ inside the shell's icon button. */
    function closeButton(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!;
    }

    /** The dialog's own "Open node" button, one per node row. */
    function openNodeButtons(): HTMLElement[] {
        return Array.from(element.querySelectorAll<HTMLElement>('button[aria-label="Open node"]'));
    }

    it('opens the flow at the clicked node by its backend id', () => {
        const openWindow = vi.spyOn(window, 'open').mockReturnValue(null);
        open(TWO_SAME_NAMED_NODES);

        openNodeButtons()[1].click();

        expect(openWindow).toHaveBeenCalledWith(`/flows/${FLOW_ID}?nodeId=12`, '_blank');
    });

    it('opens a decision model config in the shared dialog', () => {
        open({
            readable_total: 1,
            hidden_total: 0,
            categories: [{ key: 'llm_configs', items: [{ name: 'Jev prod', type: 'decision_config' }] }],
        });
        const openDialog = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({} as DialogRef);

        element.querySelector<HTMLButtonElement>('button[aria-label="Open Jev prod"]')!.click();
        TestBed.inject(HttpTestingController)
            .expectOne((request) => request.url === `${API_URL}decision-configs/`)
            .flush({
                count: 2,
                next: null,
                previous: null,
                results: [
                    { id: 20, custom_name: 'Jev staging' },
                    { id: 21, custom_name: 'Jev prod' },
                ],
            });

        expect(openDialog.mock.calls).toEqual([
            [ModelConfigDialogComponent, expect.objectContaining({ data: { kind: 'decision', configId: 21 } })],
        ]);
    });

    it.each([
        { voice: 'off', isRealtimeEnabled: false, openButtons: ['Open GPT writer'] },
        { voice: 'on', isRealtimeEnabled: true, openButtons: ['Open GPT writer', 'Open Support line'] },
    ])('offers Open on a Twilio channel only with voice $voice', ({ isRealtimeEnabled, openButtons }) => {
        open(
            {
                readable_total: 2,
                hidden_total: 0,
                categories: [
                    { key: 'llm_configs', items: [{ name: 'GPT writer', type: 'llm_config' }] },
                    { key: 'channels', items: [{ name: 'Support line', type: 'twilio_channel' }] },
                ],
            },
            isRealtimeEnabled
        );

        const labels = Array.from(element.querySelectorAll('button[aria-label^="Open "]')).map((button) =>
            button.getAttribute('aria-label')
        );
        expect(labels).toEqual(openButtons);
    });

    it('opens as a large dialog titled Secret Usage that its close button closes', () => {
        open(TWO_SAME_NAMED_NODES);
        const shell = element.querySelector<HTMLElement>('app-dialog-shell')!;

        expect(shell.classList.contains('dialog-shell--large')).toBe(true);
        expect(shell.querySelector('h2')!.textContent!.trim()).toBe('Secret Usage');

        closeButton().click();

        expect(dialogRef.close).toHaveBeenCalledTimes(1);
    });

    // Retry disappears while the usage reloads; the focus would otherwise fall out of the dialog.
    it('moves the focus to the close button when Retry is pressed after a failed load', () => {
        create();
        const http = TestBed.inject(HttpTestingController);
        http.expectOne(`${API_URL}secrets/${SECRET_ID}/usage/`).flush(
            { detail: 'Server error' },
            { status: 500, statusText: 'Server Error' }
        );
        fixture.detectChanges();
        const retry = Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => button.textContent!.trim() === 'Retry'
        )!;
        retry.focus();

        retry.click();
        fixture.detectChanges();

        expect(document.activeElement).toBe(closeButton());
        http.expectOne(`${API_URL}secrets/${SECRET_ID}/usage/`);
    });
});
