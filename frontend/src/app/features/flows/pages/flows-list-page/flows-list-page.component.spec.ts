import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { Component, CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ConfirmationDialogService, LabelSidebarComponent, SearchComponent } from '@shared/components';
import { EXPORT_WARNING_DURATION_MS } from '@shared/constants';
import { ActionCode, ExportOptions, LabelTreeNode, ListPreferences } from '@shared/models';
import { AppStorageService, ExportOptionsDialogService } from '@shared/services';
import { EMPTY, Observable, of } from 'rxjs';

import { EntityTypeResult, FlowImportResultItem, ImportResult } from '../../../../core/models/import-result.model';
import { ImportReviewDialogData, ReviewItem } from '../../../../core/models/review-item.model';
import { TransferJob } from '../../../../core/models/transfer-job.model';
import { ActiveOrgService } from '../../../../services/auth/active-org.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A, PROFILE_URL } from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { storedZip } from '../../../../shared/utils/read-export-envelope.testing';
import { FlowsFilterMenuComponent } from '../../components/filter/flows-filter-menu/flows-filter-menu.component';
import { ImportFlowOptionsPopoverComponent } from '../../components/import-flow-options-popover/import-flow-options-popover.component';
import { ImportResultDialogComponent } from '../../components/import-result-dialog/import-result-dialog.component';
import { ImportReviewDialogComponent } from '../../components/import-review-dialog/import-review-dialog.component';
import { EMPTY_FLOWS_FILTER } from '../../models/flow-filter.model';
import { FlowFilterPreset } from '../../models/flow-filter-preset.model';
import { GetGraphLightRequest } from '../../models/graph.model';
import { FlowsStorageService } from '../../services/flows-storage.service';
import { LabelsStorageService } from '../../services/labels-storage.service';
import { FlowsListPageComponent } from './flows-list-page.component';

const INSPECT_URL = '/api/graphs/import/inspect/';
const IMPORT_URL = '/api/graphs/import/';
const IMPORT_JOBS_URL = '/api/graphs/import-jobs/';
const SUMMARY: ImportResult = {
    Flow: { total: 1, created: { count: 1, items: [{ id: 3, name: 'Orders' }] }, reused: { count: 0, items: [] } },
};

/** What the server reports for a config on a provider it does not have. */
const LEFT_OUT = {
    entity_type: 'LLMConfig',
    entity_id: 4,
    name: 'My Claude',
    reason: 'provider_unavailable',
    provider_name: 'xyz',
};

const CODE_TO_REVIEW: ReviewItem = { kind: 'mcp_tool', name: 'Search', transport: 'stdio', secret_names: [] };
const REFUSAL_BODY = {
    type: 'client_error',
    errors: [
        {
            code: 'flow_with_trigger_nodes_requires_use_permission',
            detail: 'This flow contains trigger nodes.',
            attr: null,
            context: null,
        },
    ],
};

function transferJob(overrides: Partial<TransferJob>): TransferJob {
    return {
        id: 'job-1',
        kind: 'export',
        main_entity: 'Flow',
        status: 'running',
        file_name: null,
        result: null,
        error: null,
        created_at: '2026-11-06T10:00:00Z',
        finished_at: null,
        expires_at: null,
        ...overrides,
    } as TransferJob;
}

// jsdom has no ResizeObserver; the overflow directives in the header only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

let dialogOpen: ReturnType<typeof vi.fn>;
let confirm: ReturnType<typeof vi.fn>;
let toastError: ReturnType<typeof vi.fn>;
let toastWarning: ReturnType<typeof vi.fn>;
let httpMock: HttpTestingController;
/** What the user answers in the export options dialog; it completes empty when they cancel. */
let exportOptionsAnswer: Observable<ExportOptions>;
let fixture: ComponentFixture<FlowsListPageComponent>;

/**
 * Renders the page header; in select mode, with these flows picked, when any are given. `loadedFlows` is the flow
 * list; by default it holds the picked flows without their own actions (the role decides).
 */
function renderPage(
    selectedFlowIds: number[] = [],
    loadedFlows: Pick<GetGraphLightRequest, 'id' | 'name' | 'entity_actions_allowed'>[] = selectedFlowIds.map((id) => ({
        id,
        name: `Flow ${id}`,
    }))
): void {
    vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    dialogOpen = vi.fn(() => ({ closed: EMPTY }));
    confirm = vi.fn();
    toastError = vi.fn();
    toastWarning = vi.fn();
    exportOptionsAnswer = of({ includeKnowledge: true });
    const selectMode = signal(selectedFlowIds.length > 0);
    const selected = signal(selectedFlowIds);

    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            {
                provide: PermissionsService,
                useValue: { can: () => true, canAny: () => true, canEnterSecretValues: () => true },
            },
            { provide: Dialog, useValue: { open: dialogOpen } },
            { provide: ConfirmationDialogService, useValue: { confirm } },
            { provide: ExportOptionsDialogService, useValue: { ask: () => exportOptionsAnswer } },
            {
                provide: ToastService,
                useValue: {
                    error: toastError,
                    warning: toastWarning,
                    success: vi.fn(),
                },
            },
            { provide: AppStorageService, useValue: { invalidate: vi.fn() } },
            { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
            {
                provide: FlowsStorageService,
                useValue: {
                    selectMode,
                    selectedFlowIds: selected,
                    isDeleting: signal(false),
                    isAllFlowsSelected: () => false,
                    filter: signal(EMPTY_FLOWS_FILTER),
                    flows: signal(loadedFlows),
                    getFlows: () => EMPTY,
                    setFilter: vi.fn(),
                    resetFilter: vi.fn(),
                    // As the real storage: leaving select mode drops the selection.
                    setSelectMode: (enabled: boolean) => {
                        selectMode.set(enabled);
                        if (!enabled) {
                            selected.set([]);
                        }
                    },
                },
            },
            {
                provide: LabelsStorageService,
                useValue: {
                    activeLabelFilter: signal('all'),
                    labels: signal([]),
                    setActiveLabelFilter: vi.fn(),
                    loadLabels: () => EMPTY,
                },
            },
        ],
    });
    // The header with its Import button is under test; these children bring their own services.
    TestBed.overrideComponent(FlowsListPageComponent, {
        remove: {
            imports: [
                LabelSidebarComponent,
                SearchComponent,
                FlowsFilterMenuComponent,
                ImportFlowOptionsPopoverComponent,
            ],
        },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    httpMock = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(FlowsListPageComponent);
    fixture.detectChanges();
}

describe('FlowsListPageComponent flow import', () => {
    let file: File;

    beforeEach(() => {
        file = new File(['{}'], 'flow.json');
        renderPage();
    });

    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    /** Clicks Import and picks the file in the browser's file picker (a detached <input type="file">). */
    async function chooseFileToImport(): Promise<TestRequest> {
        const picker = document.createElement('input');
        vi.spyOn(picker, 'click').mockImplementation(() => undefined);
        const createElement = vi.spyOn(document, 'createElement').mockReturnValueOnce(picker);
        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.import-group__main')!.click();
        createElement.mockRestore();
        Object.defineProperty(picker, 'files', { value: [file] });
        picker.dispatchEvent(new Event('change'));
        // The file is read asynchronously before it is inspected.
        return vi.waitFor(() => httpMock.expectOne(INSPECT_URL));
    }

    async function importFileWithoutCodeToReview(): Promise<TestRequest> {
        (await chooseFileToImport()).flush({ review_items: [] });
        const request = httpMock.expectOne(IMPORT_URL);
        expect(request.request.method).toBe('POST');
        expect((request.request.body as FormData).get('file')).toBe(file);
        return request;
    }

    describe('by export version', () => {
        const FLOW_IN_FILE = { id: 3, name: 'Orders', description: 'Daily orders' };
        // The summary's flow, with the description the import file gives it.
        const ENRICHED_FLOWS: EntityTypeResult<FlowImportResultItem> = {
            total: 1,
            created: { count: 1, items: [{ id: 3, name: 'Orders', description: 'Daily orders' }] },
            reused: { count: 0, items: [] },
        };
        const ENRICHED_SUMMARY: ImportResult = { Flow: ENRICHED_FLOWS };

        it('imports a version 5 export file with the synchronous import', async () => {
            const envelope = { main_entity: 'Flow', version: 5, Flow: [FLOW_IN_FILE] };
            file = new File([JSON.stringify(envelope)], 'flow.json');

            (await importFileWithoutCodeToReview()).flush(SUMMARY);

            expect(dialogOpen).toHaveBeenCalledWith(
                ImportResultDialogComponent,
                expect.objectContaining({ data: { importResult: ENRICHED_SUMMARY } })
            );
            httpMock.expectNone((request) => request.url === IMPORT_JOBS_URL);
        });

        it('imports a version 6 archive as a background job and shows its result', async () => {
            const envelope = { main_entity: 'Flow', version: 6, Flow: [FLOW_IN_FILE] };
            file = storedZip('flows.zip', {
                'export.json': JSON.stringify(envelope),
                'files/collection-1/manual.pdf': '%PDF',
            });

            const inspect = await chooseFileToImport();
            // Only the envelope is inspected: the archive is uploaded once, by the import job.
            const inspected = (inspect.request.body as FormData).get('file') as File;
            expect(inspected).not.toBe(file);
            expect(JSON.parse(await inspected.text())).toEqual(envelope);
            inspect.flush({ review_items: [] });
            httpMock.expectNone(IMPORT_URL);
            const upload = httpMock.expectOne((request) => request.url === IMPORT_JOBS_URL);
            expect(upload.request.body).toBe(file);
            upload.flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });

            const poll = await vi.waitFor(() => httpMock.expectOne('/api/transfer-jobs/job-1/'));
            poll.flush(transferJob({ kind: 'import', status: 'completed', result: SUMMARY }));

            expect(dialogOpen).toHaveBeenCalledWith(
                ImportResultDialogComponent,
                expect.objectContaining({ data: { importResult: ENRICHED_SUMMARY } })
            );
            expect(toastError).not.toHaveBeenCalled();
        });

        it.each(['json', 'zip'])('warns once about what a %s import left out, next to its result', async (format) => {
            const envelope = JSON.stringify({ main_entity: 'Flow', version: 6, Flow: [FLOW_IN_FILE] });
            const result = { ...SUMMARY, skipped: [LEFT_OUT] };
            if (format === 'json') {
                file = new File([envelope], 'flow.json');
                (await importFileWithoutCodeToReview()).flush(result);
            } else {
                file = storedZip('flows.zip', { 'export.json': envelope });
                (await chooseFileToImport()).flush({ review_items: [] });
                httpMock
                    .expectOne((request) => request.url === IMPORT_JOBS_URL)
                    .flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
                const poll = await vi.waitFor(() => httpMock.expectOne('/api/transfer-jobs/job-1/'));
                poll.flush({ ...transferJob({ kind: 'import', status: 'completed' }), result });
            }

            expect(dialogOpen).toHaveBeenCalledWith(ImportResultDialogComponent, expect.anything());
            expect(toastWarning).toHaveBeenCalledExactlyOnceWith(
                expect.stringContaining('"My Claude"'),
                15000,
                'bottom-right',
                { fullText: true }
            );
        });
    });

    describe('the secrets the import created, reused or left unbound', () => {
        const SECRET_LEFT_UNBOUND = {
            entity_type: 'PythonNode',
            name: 'Fetch',
            field: 'python_code',
            secret_name: 'SLACK_TOKEN',
            reason: 'not_found' as const,
        };

        function summaryWithSecrets(
            created: { id: number; name: string }[],
            reused: { id: number; name: string }[],
            missing: (typeof SECRET_LEFT_UNBOUND)[]
        ): ImportResult {
            const secrets: ImportResult =
                created.length + reused.length > 0
                    ? {
                          Secret: {
                              total: created.length + reused.length,
                              created: { count: created.length, items: created },
                              reused: { count: reused.length, items: reused },
                          },
                      }
                    : {};
            return { ...SUMMARY, ...secrets, missing_secrets: missing };
        }

        const CREATED_REUSED_AND_UNBOUND = summaryWithSecrets(
            [{ id: 11, name: 'OPENAI_KEY' }],
            [{ id: 5, name: 'GITHUB_TOKEN' }],
            [SECRET_LEFT_UNBOUND]
        );

        const warnings = (): string[] => toastWarning.mock.calls.map(([message]) => String(message));

        async function importArchiveAsJob(result: ImportResult): Promise<void> {
            file = storedZip('flows.zip', { 'export.json': JSON.stringify({ main_entity: 'Flow', version: 6 }) });
            (await chooseFileToImport()).flush({ review_items: [] });
            httpMock
                .expectOne((request) => request.url === IMPORT_JOBS_URL)
                .flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
            const poll = await vi.waitFor(() => httpMock.expectOne('/api/transfer-jobs/job-1/'));
            poll.flush(transferJob({ kind: 'import', status: 'completed', result }));
        }

        it.each([
            {
                path: 'a plain JSON import',
                importWith: async (result: ImportResult) => (await importFileWithoutCodeToReview()).flush(result),
            },
            { path: 'an archive import job', importWith: importArchiveAsJob },
        ])(
            'are told in one warning after $path: the placeholders and the names left unbound, not the reused',
            async ({ importWith }) => {
                await importWith(CREATED_REUSED_AND_UNBOUND);

                await vi.waitFor(() => expect(warnings()).toHaveLength(1));
                expect(warnings()[0]).toContain('OPENAI_KEY');
                expect(warnings()[0]).toContain('Fetch — SLACK_TOKEN');
                expect(warnings()[0]).not.toContain('GITHUB_TOKEN');
                expect(dialogOpen).toHaveBeenCalledWith(ImportResultDialogComponent, expect.anything());
            }
        );

        it.each([
            { result: 'nothing about secrets', value: summaryWithSecrets([], [], []) },
            { result: 'only reused secrets', value: summaryWithSecrets([], [{ id: 5, name: 'GITHUB_TOKEN' }], []) },
        ])('show no warning when the import reports $result', async ({ value }) => {
            (await importFileWithoutCodeToReview()).flush(value);

            await vi.waitFor(() =>
                expect(dialogOpen).toHaveBeenCalledWith(ImportResultDialogComponent, expect.anything())
            );
            expect(warnings()).toEqual([]);
        });
    });

    it('explains an import refused over trigger nodes in the Use permission warning, with no result', async () => {
        (await importFileWithoutCodeToReview()).flush(REFUSAL_BODY, { status: 403, statusText: 'Forbidden' });

        expect(confirm).toHaveBeenCalledOnce();
        expect(dialogOpen).not.toHaveBeenCalled();
    });

    describe('with code to review', () => {
        async function openReview(): Promise<ImportReviewDialogData> {
            (await chooseFileToImport()).flush({ review_items: [CODE_TO_REVIEW] });
            expect(dialogOpen).toHaveBeenCalledWith(ImportReviewDialogComponent, expect.anything());
            httpMock.expectNone(IMPORT_URL);
            return dialogOpen.mock.calls[0][1].data as ImportReviewDialogData;
        }

        function collect(source: Observable<unknown>): { values: unknown[]; completed: boolean } {
            const outcome = { values: [] as unknown[], completed: false };
            source.subscribe({
                next: (value) => outcome.values.push(value),
                complete: () => (outcome.completed = true),
            });
            return outcome;
        }

        it('lists only the code-bearing nodes of each flow in the review, leaving out start, end and legacy crew nodes', async () => {
            const node = (id: number, node_type: string, node_name: string) => ({ id, node_type, node_name });
            const envelope = {
                main_entity: 'Flow',
                version: 5,
                Flow: [
                    {
                        id: 1,
                        name: 'Mixed',
                        nodes: [
                            node(10, 'StartNode', '__start__'),
                            node(11, 'CrewNode', 'Research crew'),
                            node(12, 'PythonNode', 'Clean data'),
                            node(13, 'EndNode', 'End'),
                        ],
                    },
                    { id: 2, name: 'Crew only', nodes: [node(20, 'CrewNode', 'Research crew')] },
                ],
            };
            file = new File([JSON.stringify(envelope)], 'flow.json');

            const review = await openReview();

            expect(review.allFlowNodes).toEqual({
                Mixed: [{ id: 12, name: 'Clean data', node_type: 'PythonNode' }],
                'Crew only': [],
            });
        });

        it("imports the file only when the review dialog's Import is pressed", async () => {
            const review = await openReview();

            const outcome = collect(review.importFn());
            const request = httpMock.expectOne(IMPORT_URL);
            expect((request.request.body as FormData).get('file')).toBe(file);
            request.flush(SUMMARY);

            expect(outcome.values).toEqual([SUMMARY]);
        });

        it('explains a refusal over trigger nodes and gives the review dialog no result, so it stays open', async () => {
            const review = await openReview();

            const outcome = collect(review.importFn());
            httpMock.expectOne(IMPORT_URL).flush(REFUSAL_BODY, { status: 403, statusText: 'Forbidden' });

            expect(confirm).toHaveBeenCalledOnce();
            expect(outcome).toEqual({ values: [], completed: true });
        });
    });
});

describe('FlowsListPageComponent bulk export', () => {
    const clickedLinks: string[] = [];

    beforeEach(() => {
        clickedLinks.length = 0;
        vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
            clickedLinks.push(this.href);
        });
        renderPage([1, 2]);
    });

    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    function clickButton(container: HTMLElement, label: string): void {
        const button = [...container.querySelectorAll('button')].find(
            (candidate) => candidate.textContent?.trim() === label
        );
        expect(button, `a "${label}" button`).toBeDefined();
        button!.click();
        fixture.detectChanges();
    }

    /** Clicks "Export 2 flows"; the export options dialog answers with `exportOptionsAnswer`. */
    function exportSelectedFlows(): void {
        clickButton(fixture.nativeElement as HTMLElement, 'Export 2 flows');
    }

    it('exports the selected flows with their knowledge as a job, downloads the archive and warns about what was left out', async () => {
        exportSelectedFlows();

        const start = httpMock.expectOne('/api/graphs/export-jobs/');
        expect(start.request.body).toEqual({ ids: [1, 2], include_knowledge: true });
        start.flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });

        const poll = await vi.waitFor(() => httpMock.expectOne('/api/transfer-jobs/job-1/'));
        poll.flush(
            transferJob({
                status: 'completed',
                file_name: 'bulk_2.zip',
                result: { excluded: [{ entity_type: 'Flow', entity_id: 4, name: 'Child' }] },
            })
        );
        httpMock
            .expectOne('/api/transfer-jobs/job-1/download-ticket/')
            .flush({ download_url: '/api/transfer-jobs/job-1/download/?ticket=t-1' });

        expect(clickedLinks).toEqual([new URL('/api/transfer-jobs/job-1/download/?ticket=t-1', document.baseURI).href]);
        expect(toastWarning).toHaveBeenCalledWith(
            expect.stringContaining('1 subflow (Child)'),
            EXPORT_WARNING_DURATION_MS,
            undefined
        );
    });

    it('exports the selected flows without their knowledge when the user clears it', () => {
        exportOptionsAnswer = of({ includeKnowledge: false });

        exportSelectedFlows();

        const start = httpMock.expectOne('/api/graphs/export-jobs/');
        expect(start.request.body).toEqual({ ids: [1, 2], include_knowledge: false });
        // Refused, so no job is polled after the test.
        start.flush(
            { type: 'client_error', errors: [{ code: 'too_many_jobs', detail: 'Busy.', attr: null, context: null }] },
            { status: 429, statusText: 'Too Many Requests' }
        );
    });

    it('exports nothing and keeps the selection when the user cancels the export options', () => {
        exportOptionsAnswer = EMPTY;

        exportSelectedFlows();

        httpMock.expectNone('/api/graphs/export-jobs/');
        fixture.detectChanges();
        const buttonLabels = [...(fixture.nativeElement as HTMLElement).querySelectorAll('button')].map((button) =>
            button.textContent?.trim()
        );
        expect(buttonLabels).toEqual(expect.arrayContaining(['Export 2 flows', 'Delete']));
    });

    it('downloads nothing when the export job fails', async () => {
        exportSelectedFlows();

        httpMock
            .expectOne('/api/graphs/export-jobs/')
            .flush({ job_id: 'job-1' }, { status: 202, statusText: 'Accepted' });
        const poll = await vi.waitFor(() => httpMock.expectOne('/api/transfer-jobs/job-1/'));
        poll.flush(
            transferJob({ status: 'failed', error: { code: 'export_failed', message: 'Storage is unavailable.' } })
        );

        expect(clickedLinks).toEqual([]);
    });
});

describe('FlowsListPageComponent bulk actions on flows with their own actions', () => {
    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    /** The inner button of the `<app-button>` labelled `label`. */
    function headerButton(label: string): HTMLButtonElement {
        const button = [...(fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('button')].find(
            (candidate) => candidate.textContent?.trim() === label
        );
        expect(button, `a "${label}" button`).toBeDefined();
        return button!;
    }

    function tooltipOf(button: HTMLButtonElement): string {
        return fixture.debugElement.query((element) => element.nativeElement === button).injector.get(MatTooltip)
            .message;
    }

    const ALL: ActionCode[] = [ActionCode.Read, ActionCode.Export, ActionCode.Delete];

    it.each([
        {
            case: 'every picked flow allows both',
            secondFlow: { id: 2, name: 'Payroll', entity_actions_allowed: ALL },
            enabled: true,
            exportTooltip: '',
            deleteTooltip: '',
        },
        {
            case: 'a picked flow the user may only view',
            secondFlow: { id: 2, name: 'Payroll', entity_actions_allowed: [ActionCode.Read] },
            enabled: false,
            exportTooltip: "You can't export 1 of the selected items",
            deleteTooltip: "You can't delete 1 of the selected items",
        },
        {
            case: 'a picked flow missing from the flow list (hidden from the user)',
            secondFlow: null,
            enabled: false,
            exportTooltip: "You can't export 1 of the selected items",
            deleteTooltip: "You can't delete 1 of the selected items",
        },
        {
            case: 'a picked flow without its own actions (the role, which grants all, decides)',
            secondFlow: { id: 2, name: 'Payroll' },
            enabled: true,
            exportTooltip: '',
            deleteTooltip: '',
        },
    ])('$case: Export and Delete enabled = $enabled', ({ secondFlow, enabled, exportTooltip, deleteTooltip }) => {
        const billing = { id: 1, name: 'Billing', entity_actions_allowed: ALL };
        renderPage([1, 2], secondFlow ? [billing, secondFlow] : [billing]);

        const exportButton = headerButton('Export 2 flows');
        const deleteButton = headerButton('Delete');
        expect(exportButton.disabled).toBe(!enabled);
        expect(deleteButton.disabled).toBe(!enabled);
        expect(tooltipOf(exportButton)).toBe(exportTooltip);
        expect(tooltipOf(deleteButton)).toBe(deleteTooltip);
    });
});

describe('FlowsListPageComponent label delete message', () => {
    function labelNamed(name: string): LabelTreeNode {
        return { id: 1, name, parent: null, full_path: name, created_at: '', metadata: {}, children: [] };
    }

    function deleteMessageFor(label: LabelTreeNode): string {
        TestBed.configureTestingModule({
            providers: [
                provideRouter([]),
                provideHttpClient(),
                provideHttpClientTesting(),
                // The page resets the filter and leaves select mode when it is destroyed.
                { provide: FlowsStorageService, useValue: { resetFilter: vi.fn(), setSelectMode: vi.fn() } },
                { provide: LabelsStorageService, useValue: {} },
            ],
        });
        // Only the message builder is under test, so the template is replaced with an empty one.
        TestBed.overrideComponent(FlowsListPageComponent, {
            set: { template: '', templateUrl: undefined, styleUrls: [], imports: [] },
        });
        return TestBed.createComponent(FlowsListPageComponent).componentInstance.deleteMessageForLabel(label);
    }

    it('shows a label name with markup as text, because the dialog renders the message as HTML', () => {
        const message = deleteMessageFor(labelNamed('<img src=https://example.com/x.gif>'));

        expect(message).toContain('<strong>&lt;img src=https://example.com/x.gif&gt;</strong>');
        expect(message).not.toContain('<img');
    });
});

describe('FlowsListPageComponent list preferences', () => {
    const PRESETS_URL = '/api/flow-filter-presets/';
    const DEFAULT_PRESET_ID = 9;
    const labelPreset: FlowFilterPreset = {
        id: DEFAULT_PRESET_ID,
        name: 'Billing labels',
        filter_body: { sortOrder: 'default', includedFlowIds: null, includedLabelIds: [3], customConditions: [] },
        created_at: '2026-10-30T10:00:00Z',
        updated_at: '2026-10-30T10:00:00Z',
    };

    @Component({ template: '' })
    class ElsewhereComponent {}

    let harness: RouterTestingHarness;

    beforeEach(async () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        localStorage.clear();
        TestBed.configureTestingModule({
            providers: [
                provideRouter([
                    { path: 'flows', component: FlowsListPageComponent },
                    { path: 'elsewhere', component: ElsewhereComponent },
                ]),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ActiveOrgService, useValue: { activeOrgId: () => ORGANIZATION_A.id } },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, setSuperadmin: vi.fn() },
                },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(7) } },
                {
                    provide: LabelsStorageService,
                    useValue: {
                        activeLabelFilter: signal('all'),
                        labels: signal([]),
                        setActiveLabelFilter: vi.fn(),
                        loadLabels: () => EMPTY,
                    },
                },
            ],
        });
        TestBed.overrideComponent(FlowsListPageComponent, {
            remove: { imports: [LabelSidebarComponent, SearchComponent, ImportFlowOptionsPopoverComponent] },
            add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
        });
        httpMock = TestBed.inject(HttpTestingController);
        harness = await RouterTestingHarness.create();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.clear();
    });

    function signInWithLists(lists: Partial<ListPreferences>): void {
        const user = memberOf(ORGANIZATION_A);
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        httpMock
            .expectOne(PROFILE_URL)
            .flush({ ...user, preferences: { ...user.preferences, lists: { ...user.preferences.lists, ...lists } } });
    }

    function page(): HTMLElement {
        return harness.routeNativeElement!;
    }

    function sortButtonLabel(): string {
        return page().querySelector('button.menu-trigger[aria-haspopup="menu"]')!.textContent!.trim();
    }

    function filterCount(): string | null {
        return page().querySelector('.filter-count')?.textContent?.trim() ?? null;
    }

    it('flows list applies my default preset when no filter is in the URL', async () => {
        signInWithLists({ flow_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/flows');

        httpMock
            .expectOne((request) => request.url === PRESETS_URL)
            .flush({
                count: 1,
                next: null,
                previous: null,
                results: [labelPreset],
            });
        harness.detectChanges();

        expect(filterCount()).toBe('(1)');
    });

    function flushPresets(presets: FlowFilterPreset[]): void {
        httpMock
            .expectOne((request) => request.url === PRESETS_URL)
            .flush({ count: presets.length, next: null, previous: null, results: presets });
        harness.detectChanges();
    }

    function pickSort(label: string): void {
        page().querySelector<HTMLButtonElement>('button.menu-trigger[aria-haspopup="menu"]')!.click();
        harness.detectChanges();
        Array.from(document.querySelectorAll<HTMLButtonElement>('.sort-menu .menu-item'))
            .find((item) => item.textContent!.trim() === label)!
            .click();
        harness.detectChanges();
    }

    // The preset was saved sorted Z to A; the sort the user chose wins, the preset brings only its filter.
    const sortedLabelPreset: FlowFilterPreset = {
        ...labelPreset,
        filter_body: { ...labelPreset.filter_body, sortOrder: 'name_desc' },
    };

    it('my default preset keeps the sort in the URL', async () => {
        signInWithLists({ flow_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/flows?sort=name_asc');

        flushPresets([sortedLabelPreset]);

        expect(sortButtonLabel()).toBe('Name A to Z');
        expect(filterCount()).toBe('(1)');
    });

    it('my default preset keeps my last sort', async () => {
        signInWithLists({ flow_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/flows');
        flushPresets([sortedLabelPreset]);
        pickSort('Last modified');
        await harness.navigateByUrl('/elsewhere');

        await harness.navigateByUrl('/flows');
        flushPresets([sortedLabelPreset]);

        expect(sortButtonLabel()).toBe('Last modified');
        expect(filterCount()).toBe('(1)');
    });

    it('my default preset keeps a sort I pick while it loads', async () => {
        signInWithLists({ flow_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/flows');

        pickSort('Name A to Z');
        flushPresets([sortedLabelPreset]);

        expect(sortButtonLabel()).toBe('Name A to Z');
        expect(filterCount()).toBe('(1)');
    });

    it('my default preset does not replace a filter I set while it loads', async () => {
        signInWithLists({ flow_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/flows');

        // What the filter panel does when the user applies a label filter.
        TestBed.inject(FlowsStorageService).patchFilter({ includedLabelIds: [5] });
        flushPresets([labelPreset]);

        expect(TestBed.inject(FlowsStorageService).getCurrentFilter().includedLabelIds).toEqual([5]);
    });

    it('flows list does not apply my default preset when the URL has a filter', async () => {
        signInWithLists({ flow_preset_id: { [ORGANIZATION_A.id]: DEFAULT_PRESET_ID } });
        await harness.navigateByUrl('/flows?q=billing');

        httpMock.expectNone((request) => request.url === PRESETS_URL);
        expect(filterCount()).toBeNull();
    });
});

// Open, the label sidebar's header holds the sidebar toggle; closed, the list's header does. Closed, the label
// sidebar stays mounted and is only told it is closed (it hides itself), so reopening keeps its state.
describe('FlowsListPageComponent sidebar toggle', () => {
    afterEach(() => vi.unstubAllGlobals());

    const host = () => fixture.nativeElement as HTMLElement;
    const sidebarState = () => {
        const sidebar = host().querySelector('app-label-sidebar') as (HTMLElement & { open?: boolean }) | null;
        return [sidebar?.open ?? null, sidebar];
    };
    const mainPaneToggles = () =>
        Array.from(host().querySelectorAll('app-sidebar-toggle-button button')).map((button) =>
            button.getAttribute('aria-label')
        );

    it('keeps the label sidebar while closed, and shows the main-pane toggle only then', () => {
        renderPage();
        const [openAtFirst, sidebar] = sidebarState();
        expect([openAtFirst, mainPaneToggles()]).toEqual([true, []]);

        fixture.componentInstance.toggleSidebar();
        fixture.detectChanges();
        expect([sidebarState()[0], sidebarState()[1] === sidebar, mainPaneToggles()]).toEqual([
            false,
            true,
            ['Show sidebar'],
        ]);

        host().querySelector<HTMLButtonElement>('app-sidebar-toggle-button button')!.click();
        fixture.detectChanges();
        expect([sidebarState()[0], sidebarState()[1] === sidebar, mainPaneToggles()]).toEqual([true, true, []]);
    });
});
