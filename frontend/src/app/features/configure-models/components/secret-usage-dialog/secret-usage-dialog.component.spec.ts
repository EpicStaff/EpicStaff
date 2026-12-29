import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ModelConfigDialogComponent } from '@shared/components';
import { NodeType, SecretUsageCategoryDto, SecretUsageNodeDto, SecretUsageResponse } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef, FakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { CreateCustomToolDialogComponent } from '../../../../user-settings-page/tools/custom-tool-editor/create-custom-tool-dialog/create-custom-tool-dialog.component';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import { RealtimeConfigDialogComponent } from '../realtime-config-dialog/realtime-config-dialog.component';
import { AddEditChannelDialogComponent } from '../voice-settings-section/add-edit-channel-dialog/add-edit-channel-dialog.component';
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

/** A category of named resources (configs, tools, channels) as the server sends it. */
interface NamedUsageCategory {
    key: SecretUsageCategoryDto['key'];
    items: { id: number; name: string; type: string }[];
}

/** A usage response listing named resources. */
function namedUsage(...categories: NamedUsageCategory[]): SecretUsageResponse {
    const readableTotal = categories.reduce((total, category) => total + category.items.length, 0);
    return { readable_total: readableTotal, hidden_total: 0, categories: categories as SecretUsageCategoryDto[] };
}

/** Answers the dialog's lookups under `path`, whether it asks for the whole list or for one record by id. */
function answerLookups(path: string, records: { id: number; [field: string]: unknown }[]): void {
    const listUrl = `${API_URL}${path}`;
    for (const request of TestBed.inject(HttpTestingController).match((candidate) =>
        candidate.url.startsWith(listUrl)
    )) {
        const id = Number(request.request.url.slice(listUrl.length).replace(/\/$/, ''));
        request.flush(
            id
                ? records.find((record) => record.id === id)!
                : { count: records.length, next: null, previous: null, results: records }
        );
    }
}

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
    let dialogRef: FakeDialogRef;

    /** Opens the dialog with its usage request still pending. */
    function create(isRealtimeEnabled = false): void {
        dialogRef = createFakeDialogRef();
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
        // Opens the first visible flow's nodes, if any: a hidden flow and other categories have no toggle.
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

    it('opens a decision model config in the shared dialog', () => {
        open(namedUsage({ key: 'llm_configs', items: [{ id: 21, name: 'Jev prod', type: 'decision_config' }] }));
        const openDialog = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({} as DialogRef);

        element.querySelector<HTMLButtonElement>('button[aria-label="Open Jev prod"]')!.click();
        answerLookups('decision-configs/', [
            { id: 20, custom_name: 'Jev staging' },
            { id: 21, custom_name: 'Jev prod' },
        ]);

        expect(openDialog.mock.calls).toEqual([
            [ModelConfigDialogComponent, expect.objectContaining({ data: { kind: 'decision', configId: 21 } })],
        ]);
    });

    it.each([
        { type: 'openai_realtime_config', label: 'Voice' },
        { type: 'elevenlabs_realtime_config', label: 'Voice' },
        { type: 'gemini_realtime_config', label: 'Voice' },
        { type: 'openai_realtime_transcription_config', label: 'Transcription' },
    ])('labels a $type row as $label', ({ type, label }) => {
        open(namedUsage({ key: 'llm_configs', items: [{ id: 40, name: 'Front desk', type }] }), true);

        expect(element.querySelector('.secret-usage-dialog__row-type')?.textContent?.trim()).toBe(label);
    });

    it.each([
        { type: 'openai_realtime_config', path: 'openai-realtime-configs/', provider: 'openai' },
        { type: 'openai_realtime_transcription_config', path: 'openai-realtime-configs/', provider: 'openai' },
        { type: 'elevenlabs_realtime_config', path: 'elevenlabs-realtime-configs/', provider: 'elevenlabs' },
        { type: 'gemini_realtime_config', path: 'gemini-realtime-configs/', provider: 'gemini' },
    ])('opens a $type row in the voice config dialog of its provider', ({ type, path, provider }) => {
        open(namedUsage({ key: 'llm_configs', items: [{ id: 41, name: 'Front desk', type }] }), true);
        const openDialog = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({} as DialogRef);

        element.querySelector<HTMLButtonElement>('button[aria-label="Open Front desk"]')!.click();
        answerLookups(path, [
            { id: 40, custom_name: 'Front desk' },
            { id: 41, custom_name: 'Front desk' },
        ]);

        expect(openDialog.mock.calls).toEqual([
            [
                RealtimeConfigDialogComponent,
                expect.objectContaining({ data: { provider, config: expect.objectContaining({ id: 41 }) } }),
            ],
        ]);
    });

    it('lists two same-named configs as two rows and opens each by its own id', () => {
        open(
            namedUsage({
                key: 'llm_configs',
                items: [
                    { id: 30, name: 'Prod', type: 'llm_config' },
                    { id: 31, name: 'Prod', type: 'llm_config' },
                ],
            })
        );
        const openDialog = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({} as DialogRef);
        const openButtons = element.querySelectorAll<HTMLButtonElement>('button[aria-label="Open Prod"]');

        openButtons[1].click();
        answerLookups('llm-configs/', [
            { id: 30, custom_name: 'Prod' },
            { id: 31, custom_name: 'Prod' },
        ]);

        expect(openButtons).toHaveLength(2);
        expect(openDialog.mock.calls).toEqual([
            [ModelConfigDialogComponent, expect.objectContaining({ data: { kind: 'llm', configId: 31 } })],
        ]);
    });

    it('lists two same-named Twilio channels as two rows and opens each by its own id', () => {
        open(
            namedUsage({
                key: 'channels',
                items: [
                    { id: 50, name: 'Support line', type: 'twilio_channel' },
                    { id: 51, name: 'Support line', type: 'twilio_channel' },
                ],
            }),
            true
        );
        const openDialog = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({} as DialogRef);
        const openButtons = element.querySelectorAll<HTMLButtonElement>('button[aria-label="Open Support line"]');

        openButtons[1].click();
        answerLookups('realtime-channels/', [
            { id: 50, name: 'Support line', channel_type: 'twilio' },
            { id: 51, name: 'Support line', channel_type: 'twilio' },
        ]);

        expect(openButtons).toHaveLength(2);
        expect(openDialog.mock.calls).toEqual([
            [
                AddEditChannelDialogComponent,
                expect.objectContaining({
                    data: expect.objectContaining({ channel: expect.objectContaining({ id: 51 }) }),
                }),
            ],
        ]);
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

    it('lists two same-named Python tools as two rows and opens each by its own id', () => {
        open(
            namedUsage({
                key: 'tools',
                items: [
                    { id: 60, name: 'Stripe sync', type: 'python_code_tool' },
                    { id: 61, name: 'Stripe sync', type: 'python_code_tool' },
                ],
            })
        );
        const openDialog = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({} as DialogRef);
        const openButtons = element.querySelectorAll<HTMLButtonElement>('button[aria-label="Open Stripe sync"]');

        openButtons[1].click();
        answerLookups('python-code-tool/', [
            { id: 60, name: 'Stripe sync' },
            { id: 61, name: 'Stripe sync' },
        ]);

        expect(openButtons).toHaveLength(2);
        expect(openDialog.mock.calls).toEqual([
            [
                CreateCustomToolDialogComponent,
                expect.objectContaining({
                    data: expect.objectContaining({ selectedTool: expect.objectContaining({ id: 61 }) }),
                }),
            ],
        ]);
    });

    it('lists one OpenAI voice config holding both keys as a Voice row and a Transcription row', () => {
        open(
            namedUsage({
                key: 'llm_configs',
                items: [
                    { id: 41, name: 'Front desk', type: 'openai_realtime_config' },
                    { id: 41, name: 'Front desk', type: 'openai_realtime_transcription_config' },
                ],
            }),
            true
        );

        const rowTypes = Array.from(element.querySelectorAll('.secret-usage-dialog__row-type')).map((label) =>
            label.textContent?.trim()
        );
        expect(rowTypes).toEqual(['Voice', 'Transcription']);
        expect(element.querySelectorAll('button[aria-label="Open Front desk"]')).toHaveLength(2);
    });

    it('opens a voice config created after the voice config list was loaded', async () => {
        open(
            namedUsage({ key: 'llm_configs', items: [{ id: 41, name: 'Front desk', type: 'openai_realtime_config' }] }),
            true
        );
        TestBed.inject(OpenAIRealtimeConfigStorageService).getAllConfigs().subscribe();
        answerLookups('openai-realtime-configs/', [{ id: 40, custom_name: 'Reception' }]);
        const openDialog = vi.spyOn(TestBed.inject(Dialog), 'open').mockReturnValue({} as DialogRef);

        element.querySelector<HTMLButtonElement>('button[aria-label="Open Front desk"]')!.click();
        answerLookups('openai-realtime-configs/', [
            { id: 40, custom_name: 'Reception' },
            { id: 41, custom_name: 'Front desk' },
        ]);

        const toasts = await firstValueFrom(TestBed.inject(ToastService).toasts$);
        expect(toasts.filter((toast) => toast.type === 'error')).toEqual([]);
        expect(openDialog.mock.calls).toEqual([
            [
                RealtimeConfigDialogComponent,
                expect.objectContaining({ data: { provider: 'openai', config: expect.objectContaining({ id: 41 }) } }),
            ],
        ]);
    });

    it.each([
        { voice: 'off', isRealtimeEnabled: false, openButtons: ['Open GPT writer'] },
        {
            voice: 'on',
            isRealtimeEnabled: true,
            openButtons: ['Open GPT writer', 'Open Front desk', 'Open Support line'],
        },
    ])(
        'offers Open on voice configs and Twilio channels only with voice $voice',
        ({ isRealtimeEnabled, openButtons }) => {
            open(
                namedUsage(
                    {
                        key: 'llm_configs',
                        items: [
                            { id: 1, name: 'GPT writer', type: 'llm_config' },
                            { id: 2, name: 'Front desk', type: 'gemini_realtime_config' },
                        ],
                    },
                    { key: 'channels', items: [{ id: 3, name: 'Support line', type: 'twilio_channel' }] }
                ),
                isRealtimeEnabled
            );

            const labels = Array.from(element.querySelectorAll('button[aria-label^="Open "]')).map((button) =>
                button.getAttribute('aria-label')
            );
            expect(labels).toEqual(openButtons);
        }
    );
});
