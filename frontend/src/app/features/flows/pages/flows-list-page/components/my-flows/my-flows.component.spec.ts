import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { AuthorshipDetailsDialogService, ConfirmationDialogService, ConfirmationResult } from '@shared/components';
import { of, throwError } from 'rxjs';

import { TransferExportService } from '../../../../../../core/services/transfer-export.service';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../services/config';
import { ToastService } from '../../../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../../../services/recycle-bin';
import { GetGraphLightRequest } from '../../../../models/graph.model';
import { FlowsApiService } from '../../../../services/flows-api.service';
import { FlowsStorageService } from '../../../../services/flows-storage.service';
import { LabelsStorageService } from '../../../../services/labels-storage.service';
import { RunGraphService } from '../../../../services/run-graph-session.service';
import { MyFlowsComponent } from './my-flows.component';

const FLOW: GetGraphLightRequest = { id: 337, uuid: 'flow-337', name: 'Test Flow 1', description: '' };

// jsdom has no ResizeObserver; the "Last modified" strip measures itself with one.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

interface Rendered {
    fixture: ComponentFixture<MyFlowsComponent>;
    host: HTMLElement;
    getGraphsLight: ReturnType<typeof vi.fn>;
    copyGraph: ReturnType<typeof vi.fn>;
}

function render(flows: GetGraphLightRequest[] = [FLOW]): Rendered {
    const getGraphsLight = vi.fn(() => of(flows));
    const copyGraph = vi.fn();
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            { provide: FlowsApiService, useValue: { getGraphsLight, copyGraph } },
            { provide: LabelsStorageService, useValue: { labels: signal([]), activeLabelFilter: signal('all') } },
            { provide: AuthorshipDetailsDialogService, useValue: { open: vi.fn() } },
            { provide: PermissionsService, useValue: { can: () => true } },
            { provide: ToastService, useValue: { error: vi.fn(), success: vi.fn() } },
            { provide: RunGraphService, useValue: {} },
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
        ],
    });
    const fixture = TestBed.createComponent(MyFlowsComponent);
    // The first pass loads the flows, the second renders their cards.
    fixture.detectChanges();
    fixture.detectChanges();
    return { fixture, host: fixture.nativeElement as HTMLElement, getGraphsLight, copyGraph };
}

function chooseCardMenuItem({ fixture, host }: Rendered, label: string): void {
    host.querySelector<HTMLButtonElement>('.flow-card .card-main .menu-button')!.click();
    fixture.detectChanges();
    Array.from(host.querySelectorAll<HTMLElement>('.context-menu .menu-item'))
        .find((menuItem) => menuItem.textContent?.trim() === label)!
        .click();
    fixture.detectChanges();
}

describe('MyFlowsComponent copy action', () => {
    afterEach(() => vi.restoreAllMocks());

    /** Chooses Copy on the card; the name dialog answers with `answer` (undefined: the user closed it). */
    function copyWithName(rendered: Rendered, answer: string | undefined): void {
        // Spy on the Dialog instance the component actually injected (DialogModule provides its own).
        vi.spyOn(rendered.fixture.debugElement.injector.get(Dialog), 'open').mockReturnValue({
            closed: of(answer),
        } as unknown as DialogRef<unknown, unknown>);
        chooseCardMenuItem(rendered, 'Copy');
    }

    it('copies under the name entered, trimmed, and reloads the list', () => {
        const rendered = render();
        rendered.copyGraph.mockReturnValue(of({ id: 400, name: 'Test Flow 1 #2' }));
        const loadsBefore = rendered.getGraphsLight.mock.calls.length;

        copyWithName(rendered, '  Test Flow 1  ');

        expect(rendered.copyGraph).toHaveBeenCalledExactlyOnceWith(337, 'Test Flow 1');
        expect(rendered.getGraphsLight).toHaveBeenCalledTimes(loadsBefore + 1);
    });

    it.each([
        ['closed', undefined],
        ['left blank', '   '],
    ])('copies nothing when the name dialog is %s', (_case, answer) => {
        const rendered = render();

        copyWithName(rendered, answer);

        expect(rendered.copyGraph).not.toHaveBeenCalled();
    });

    it('explains a refusal over Human approval node approvers in a dialog, not the generic failure toast', () => {
        const rendered = render();
        const confirm = vi
            .spyOn(TestBed.inject(ConfirmationDialogService), 'confirm')
            .mockReturnValue(of<ConfirmationResult>('close'));
        rendered.copyGraph.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 403,
                        error: {
                            type: 'client_error',
                            errors: [{ code: 'approvers_need_run_permission', detail: 'Refused.', attr: null }],
                        },
                    })
            )
        );
        vi.spyOn(console, 'error').mockImplementation(() => undefined);

        copyWithName(rendered, 'Test Flow 1');

        expect(confirm).toHaveBeenCalledOnce();
        expect(TestBed.inject(ToastService).error).not.toHaveBeenCalled();
    });
});

describe('MyFlowsComponent export action', () => {
    function overlayElement(): HTMLElement {
        return TestBed.inject(OverlayContainer).getContainerElement();
    }

    function clickDialogButton(fixture: ComponentFixture<MyFlowsComponent>, label: string): void {
        [...overlayElement().querySelectorAll<HTMLButtonElement>('[role="dialog"] button')]
            .find((button) => button.textContent?.trim() === label)!
            .click();
        fixture.detectChanges();
    }

    it.each([
        ['left ticked', false, true],
        ['cleared', true, false],
    ])(
        'exports the flow with include_knowledge matching the knowledge box %s',
        (_case, clearKnowledge, includeKnowledge) => {
            const rendered = render();

            chooseCardMenuItem(rendered, 'Export');
            if (clearKnowledge) {
                const option = [...overlayElement().querySelectorAll('label')].find((label) =>
                    label.textContent?.includes('Include knowledge data')
                );
                option!.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click();
                rendered.fixture.detectChanges();
            }
            clickDialogButton(rendered.fixture, 'Export');

            const start = TestBed.inject(HttpTestingController).expectOne('/api/graphs/export-jobs/');
            expect(start.request.body).toEqual({ ids: [FLOW.id], include_knowledge: includeKnowledge });
        }
    );

    it('exports nothing on Cancel', () => {
        const rendered = render();

        chooseCardMenuItem(rendered, 'Export');
        clickDialogButton(rendered.fixture, 'Cancel');

        TestBed.inject(HttpTestingController).expectNone('/api/graphs/export-jobs/');
    });
});

describe('MyFlowsComponent subflow the user cannot see', () => {
    // A subflow missing from the caller's flow list is one they cannot see: its row is listed by name only.
    it('lists it by name and offers no menu on it', () => {
        const { fixture, host } = render([
            {
                ...FLOW,
                subflows: [{ id: 366, name: 'Subflow 1', description: '', updated_at: '2026-09-01T10:00:00Z' }],
            },
        ]);
        const flowCard = host.querySelector<HTMLElement>('.flow-card')!;
        flowCard.querySelector<HTMLElement>('.card-actions app-button')!.click();
        fixture.detectChanges();

        expect(flowCard.querySelector('.subflow-item')?.textContent).toContain('Subflow 1');
        expect(flowCard.querySelector('.subflow-item .menu-button')).toBeNull();
    });
});

describe('MyFlowsComponent run action', () => {
    const REPORT_FLOW: GetGraphLightRequest = { id: 9, uuid: 'uuid-9', name: 'Report', description: '' };

    function runFailingWith(error: HttpErrorResponse): ReturnType<typeof vi.fn> {
        const toastError = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                {
                    provide: FlowsStorageService,
                    useValue: {
                        filteredFlows: signal([]),
                        isFlowsLoaded: signal(false),
                        selectMode: signal(false),
                        selectedFlowIds: signal([]),
                        getFlows: () => of([]),
                    },
                },
                { provide: LabelsStorageService, useValue: { activeLabelFilter: signal('all') } },
                { provide: FlowsApiService, useValue: {} },
                { provide: RunGraphService, useValue: { runGraph: () => throwError(() => error) } },
                { provide: ToastService, useValue: { success: vi.fn(), error: toastError } },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                { provide: TransferExportService, useValue: {} },
            ],
        });
        vi.spyOn(console, 'error').mockImplementation(() => undefined);
        const fixture = TestBed.createComponent(MyFlowsComponent);
        fixture.detectChanges();
        fixture.componentInstance.handleFlowCardAction({ action: 'run', flow: REPORT_FLOW });
        return toastError;
    }

    afterEach(() => vi.restoreAllMocks());

    it.each([
        [
            'the reason the server gave',
            new HttpErrorResponse({
                status: 400,
                error: {
                    type: 'client_error',
                    errors: [{ code: 'unknown', detail: 'No node connected to start node', attr: null, context: null }],
                },
            }),
            'Couldn\'t run "Report". No node connected to start node',
        ],
        [
            'an unreachable server',
            new HttpErrorResponse({ status: 0, error: new ProgressEvent('error') }),
            'Couldn\'t run "Report". The server couldn\'t be reached.',
        ],
    ])('names the flow and states %s', (_case, error, expected) => {
        const toastError = runFailingWith(error);

        expect(toastError).toHaveBeenCalledOnce();
        const [message, , , options] = toastError.mock.calls[0];
        expect(message).toBe(expected);
        expect(options?.fullText ?? false).toBe(false);
    });
});
