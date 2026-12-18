import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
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

    function open(response: SecretUsageResponse, isRealtimeEnabled = false): void {
        TestBed.configureTestingModule({
            imports: [SecretUsageDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: ConfigService, useValue: { apiUrl: API_URL, isRealtimeEnabled } },
                { provide: DialogRef, useValue: { close: vi.fn() } },
                { provide: DIALOG_DATA, useValue: { secretId: SECRET_ID, secretName: 'STRIPE_KEY' } },
            ],
        });
        fixture = TestBed.createComponent(SecretUsageDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        TestBed.inject(HttpTestingController).expectOne(`${API_URL}secrets/${SECRET_ID}/usage/`).flush(response);
        fixture.detectChanges();
        // Opens the first visible flow's nodes, if any: a hidden flow and other categories have no toggle.
        element.querySelector<HTMLElement>('.secret-usage-dialog__nodes-toggle')?.click();
        fixture.detectChanges();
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

    describe('a flow the user cannot view', () => {
        const WITH_HIDDEN_FLOW: SecretUsageResponse = {
            readable_total: 2,
            hidden_total: 0,
            categories: [
                {
                    key: 'flows',
                    items: [
                        { id: null, name: 'Payroll', nodes: [] },
                        {
                            id: FLOW_ID,
                            name: 'Billing',
                            nodes: [
                                { id: 11, node_number: 1, name: 'Fetch', node_type: NodeType.PYTHON, code_field: null },
                            ],
                        },
                    ],
                },
            ],
        };

        function flowRow(name: string): HTMLElement {
            return Array.from(element.querySelectorAll<HTMLElement>('.secret-usage-dialog__row')).find((row) =>
                row.textContent?.includes(name)
            )!;
        }

        it('is listed by name with a lock, with no nodes to show and no way to open it', () => {
            open(WITH_HIDDEN_FLOW);

            const row = flowRow('Payroll');
            expect(row.querySelector(`[aria-label="You don't have access to this flow"]`)).not.toBeNull();
            expect(row.querySelector('button')).toBeNull();
            expect(flowRow('Billing').querySelector('button[aria-label="Open flow"]')).not.toBeNull();
        });

        it('counts as a flow', () => {
            open(WITH_HIDDEN_FLOW);

            expect(element.querySelector('.secret-usage-dialog__category-count')?.textContent?.trim()).toBe('2');
        });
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
});
