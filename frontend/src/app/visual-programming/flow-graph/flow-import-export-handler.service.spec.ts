import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { Observable, of, Subject, throwError } from 'rxjs';

import { GraphContentDto, PartialImportResponse } from '../../features/flows/models/graph.model';
import { FlowCopyImportFacadeService } from '../../features/flows/services/flow-copy-import-facade.service';
import { ConfigService } from '../../services/config';
import { ToastService } from '../../services/notifications';
import { DecisionConfigStorageService } from '../../shared/services/llms/decision-config-storage.service';
import { LlmConfigStorageService } from '../../shared/services/llms/llm-config-storage.service';
import { NodeModel } from '../core/models/node.model';
import { FlowService } from '../services/flow.service';
import { FlowImportExportService, ImportedContentHandler } from './flow-import-export-handler.service';
import { FlowSelectionManagerService } from './flow-selection-manager.service';

const FLOW_ID = 7;
const PARTIAL_EXPORT_JOBS_URL = `/api/graphs/${FLOW_ID}/partial-export-jobs/`;
const CDT_EXPORT_JOBS_URL = '/api/classification-decision-table-node/export-jobs/';

function node(id: string, type: NodeType, backendId: number | null): NodeModel {
    return {
        id,
        backendId,
        type,
        node_name: id,
        data: {},
        position: { x: 0, y: 0 },
        ports: [],
        size: { width: 100, height: 100 },
        input_map: {},
        output_variable_path: null,
    } as unknown as NodeModel;
}

/** Sets up the import side of the service: the server answers a picked node file with `answer`. */
function configureImport(options: {
    answer: () => Observable<unknown>;
    /** Stands in for the ToastService. */
    toast: object;
    /** Stands in for the reload of the cached secrets list; the real storage when left out. */
    secretsReload?: Observable<void>;
}): void {
    const { answer, toast, secretsReload } = options;
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            FlowImportExportService,
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: ToastService, useValue: toast },
            { provide: FlowSelectionManagerService, useValue: { selectedNodeIds: signal<string[]>([]) } },
            { provide: FlowCopyImportFacadeService, useValue: { partialImport: answer } },
            ...(secretsReload
                ? [{ provide: SecretsStorageService, useValue: { reloadIfLoaded: () => secretsReload } }]
                : []),
        ],
    });
}

/** The user picks a node file in the dialog the import opens. */
function pickNodeFile(onImported: ImportedContentHandler): void {
    const fileInput = document.createElement('input');
    vi.spyOn(document, 'createElement').mockReturnValue(fileInput);
    vi.spyOn(fileInput, 'click').mockImplementation(() => undefined);

    TestBed.inject(FlowImportExportService).onImportNodes(FLOW_ID, onImported);
    Object.defineProperty(fileInput, 'files', { value: [new File(['{}'], 'nodes.zip')] });
    fileInput.dispatchEvent(new Event('change'));
}

describe('FlowImportExportService', () => {
    let service: FlowImportExportService;
    let httpMock: HttpTestingController;
    let selectedNodeIds: ReturnType<typeof signal<string[]>>;
    let toast: {
        show: () => number;
        remove: () => void;
        success: ReturnType<typeof vi.fn>;
        warning: ReturnType<typeof vi.fn>;
        error: ReturnType<typeof vi.fn>;
    };

    beforeEach(() => {
        selectedNodeIds = signal<string[]>([]);
        toast = { show: () => 1, remove: () => undefined, success: vi.fn(), warning: vi.fn(), error: vi.fn() };
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                FlowImportExportService,
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ToastService, useValue: toast },
                { provide: FlowSelectionManagerService, useValue: { selectedNodeIds } },
                { provide: FlowCopyImportFacadeService, useValue: {} },
            ],
        });
        TestBed.inject(FlowService).setFlow({
            nodes: [
                node('start', NodeType.START, 1),
                node('python-1', NodeType.PYTHON, 11),
                node('table-1', NodeType.CLASSIFICATION_TABLE, 12),
                node('table-2', NodeType.CLASSIFICATION_TABLE, 13),
                node('human-1', NodeType.HUMAN_APPROVAL, 14),
            ],
            connections: [],
            storageFilePermissions: [],
        });
        service = TestBed.inject(FlowImportExportService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        httpMock.verify();
        vi.restoreAllMocks();
    });

    it('warns to save first and starts no export while the flow has unsaved changes', () => {
        selectedNodeIds.set(['table-1', 'table-2']);

        service.onExportSelectedAsJson(FLOW_ID, true);
        service.onExportSelectedAsCsv(true);
        service.onExportAllAsJson(FLOW_ID, true);

        expect(toast.warning.mock.calls.map(([message]) => message)).toEqual([
            'Save the flow before exporting',
            'Save the flow before exporting',
            'Save the flow before exporting',
        ]);
        httpMock.expectNone(() => true);
    });

    it('sends the backend ids of the exported nodes, grouped by node type', () => {
        selectedNodeIds.set(['python-1', 'human-1']);
        service.onExportSelectedAsJson(FLOW_ID, false);
        const selectedBody = httpMock.expectOne(PARTIAL_EXPORT_JOBS_URL).request.body as Record<string, number[]>;
        expect(selectedBody['python_node_list']).toEqual([11]);
        expect(selectedBody['human_approval_node_list']).toEqual([14]);
        expect(selectedBody['classification_decision_table_node_list']).toEqual([]);

        // The whole flow leaves Start and End out.
        service.onExportAllAsJson(FLOW_ID, false);
        const allBody = httpMock.expectOne(PARTIAL_EXPORT_JOBS_URL).request.body as Record<string, number[]>;
        expect(allBody['python_node_list']).toEqual([11]);
        expect(allBody['classification_decision_table_node_list']).toEqual([12, 13]);

        // Each selected decision table goes to the server CSV in a job of its own.
        selectedNodeIds.set(['table-2', 'python-1', 'table-1']);
        service.onExportSelectedAsCsv(false);
        expect(httpMock.match(CDT_EXPORT_JOBS_URL).map((request) => request.request.body)).toEqual([
            { ids: [12], export_format: 'csv' },
            { ids: [13], export_format: 'csv' },
        ]);
    });
});

describe('FlowImportExportService — importing', () => {
    afterEach(() => vi.restoreAllMocks());

    /** Imports a node file the server answers with `answer`; returns the toasts shown. */
    function importNodes(answer: Observable<unknown>, onImported: ImportedContentHandler) {
        const toast = { success: vi.fn(), warning: vi.fn(), error: vi.fn() };
        configureImport({ answer: () => answer, toast });
        pickNodeFile(onImported);
        return toast;
    }

    it('states why the import failed', () => {
        const refusal = new HttpErrorResponse({
            status: 400,
            error: {
                type: 'client_error',
                errors: [{ code: 'invalid', detail: 'The file is not a node export.', attr: null, context: null }],
            },
        });
        const onImported = vi.fn();

        const toast = importNodes(
            throwError(() => refusal),
            onImported
        );

        expect(toast.error.mock.calls.map(([message]) => message)).toEqual([
            "Couldn't import the nodes. The file is not a node export.",
        ]);
        expect(onImported).not.toHaveBeenCalled();
    });

    it('warns once about what the import left out, next to its success message', () => {
        const leftOut = {
            entity_type: 'LLMConfig',
            entity_id: 4,
            name: 'My Claude',
            reason: 'provider_unavailable',
            provider_name: 'xyz',
        };

        const toast = importNodes(of({ content: {}, summary: {}, skipped: [leftOut] }), () => true);

        expect(toast.success).toHaveBeenCalledOnce();
        expect(toast.warning).toHaveBeenCalledExactlyOnceWith(
            expect.stringContaining('"My Claude"'),
            15000,
            'bottom-right',
            { fullText: true }
        );
    });
});

describe('FlowImportExportService — a successful import', () => {
    const LLM_CONFIGS_URL = '/api/llm-configs/';
    const EXISTING_CONFIG = { id: 1, custom_name: 'gpt-4o default' };
    const IMPORTED_CONFIG = { id: 2, custom_name: 'claude classifier' };
    const DECISION_CONFIGS_URL = '/api/decision-configs/';
    const EXISTING_DECISION_CONFIG = { id: 11, custom_name: 'default router' };
    const IMPORTED_DECISION_CONFIG = { id: 12, custom_name: 'imported router' };

    // The partial import answer: the file's nodes (never written to the flow) plus the dependency rows the import
    // created or reused, summarised per entity type like a full flow import.
    const importedContent = {
        decision_table_node_list: [{ id: 501, node_name: 'Route ticket', llm_config: IMPORTED_CONFIG.id }],
        edge_list: [],
    };
    function partialImportAnswer(summary: Record<string, unknown>) {
        return {
            content: importedContent,
            summary: { ...summary, warnings: [] },
            skipped: [{ entity_type: 'RealtimeConfig', entity_id: 9, name: 'voice', reason: 'disabled' }],
        };
    }
    const emptyEntityResult = { total: 0, created: { count: 0, items: [] }, reused: { count: 0, items: [] } };

    let httpMock: HttpTestingController;
    let toastSuccess: ReturnType<typeof vi.fn>;
    let llmConfigs: LlmConfigStorageService;
    let decisionConfigs: DecisionConfigStorageService;
    let backendAnswer: ReturnType<typeof partialImportAnswer>;

    function importFile(answer: ReturnType<typeof partialImportAnswer>, onImported: ImportedContentHandler): void {
        backendAnswer = answer;
        pickNodeFile(onImported);
    }

    beforeEach(() => {
        toastSuccess = vi.fn();
        configureImport({
            answer: () => of(backendAnswer),
            toast: { success: toastSuccess, warning: vi.fn(), error: vi.fn() },
        });
        httpMock = TestBed.inject(HttpTestingController);
        llmConfigs = TestBed.inject(LlmConfigStorageService);
        // The editor has already loaded the LLM configs before the import.
        llmConfigs.getAllConfigs().subscribe();
        httpMock
            .expectOne((request) => request.url === LLM_CONFIGS_URL)
            .flush({ count: 1, next: null, previous: null, results: [EXISTING_CONFIG] });
        // The flow issues panel has already loaded the decision configs too.
        decisionConfigs = TestBed.inject(DecisionConfigStorageService);
        decisionConfigs.getAllConfigs().subscribe();
        httpMock
            .expectOne((request) => request.url === DECISION_CONFIGS_URL)
            .flush({ count: 1, next: null, previous: null, results: [EXISTING_DECISION_CONFIG] });
    });

    afterEach(() => {
        httpMock.verify();
        vi.restoreAllMocks();
    });

    it('reloads the LLM configs the import brought in, so its nodes find their model configuration', () => {
        const onImported = vi.fn(() => true);

        importFile(
            partialImportAnswer({
                LLMConfig: {
                    total: 1,
                    created: { count: 1, items: [{ id: IMPORTED_CONFIG.id, name: IMPORTED_CONFIG.custom_name }] },
                    reused: { count: 0, items: [] },
                },
            }),
            onImported
        );

        httpMock
            .expectOne((request) => request.url === LLM_CONFIGS_URL)
            .flush({ count: 2, next: null, previous: null, results: [EXISTING_CONFIG, IMPORTED_CONFIG] });
        expect(llmConfigs.configs().map((config) => config.id)).toEqual([1, 2]);
        expect(onImported.mock.calls).toEqual([[importedContent]]);
        expect(toastSuccess).toHaveBeenCalledTimes(1);
    });

    it('keeps the loaded LLM configs when the import brought no configs', () => {
        const onImported = vi.fn(() => true);

        importFile(
            partialImportAnswer({ LLMConfig: emptyEntityResult, PythonCodeTool: emptyEntityResult }),
            onImported
        );

        httpMock.expectNone((request) => request.url === LLM_CONFIGS_URL);
        expect(llmConfigs.configs().map((config) => config.id)).toEqual([1]);
        expect(onImported.mock.calls).toEqual([[importedContent]]);
        expect(toastSuccess).toHaveBeenCalledTimes(1);
    });

    it('reloads the decision configs the import brought in, so its decision tables find their config', () => {
        const onImported = vi.fn(() => true);

        importFile(
            partialImportAnswer({
                DecisionConfig: {
                    total: 1,
                    created: {
                        count: 1,
                        items: [{ id: IMPORTED_DECISION_CONFIG.id, name: IMPORTED_DECISION_CONFIG.custom_name }],
                    },
                    reused: { count: 0, items: [] },
                },
            }),
            onImported
        );

        httpMock
            .expectOne((request) => request.url === DECISION_CONFIGS_URL)
            .flush({
                count: 2,
                next: null,
                previous: null,
                results: [EXISTING_DECISION_CONFIG, IMPORTED_DECISION_CONFIG],
            });
        expect(decisionConfigs.configs().map((config) => config.id)).toEqual([11, 12]);
        expect(onImported.mock.calls).toEqual([[importedContent]]);
    });

    it('reloads the configs at once, while the nodes wait for the secrets the import created', () => {
        const secretsReload = new Subject<void>();
        vi.spyOn(TestBed.inject(SecretsStorageService), 'reloadIfLoaded').mockReturnValue(secretsReload);
        const onImported = vi.fn(() => true);

        importFile(
            partialImportAnswer({
                LLMConfig: {
                    total: 1,
                    created: { count: 1, items: [{ id: IMPORTED_CONFIG.id, name: IMPORTED_CONFIG.custom_name }] },
                    reused: { count: 0, items: [] },
                },
                Secret: {
                    total: 1,
                    created: { count: 1, items: [{ id: 21, name: 'OPENAI_KEY' }] },
                    reused: { count: 0, items: [] },
                },
            }),
            onImported
        );

        httpMock
            .expectOne((request) => request.url === LLM_CONFIGS_URL)
            .flush({ count: 2, next: null, previous: null, results: [EXISTING_CONFIG, IMPORTED_CONFIG] });
        expect(llmConfigs.configs().map((config) => config.id)).toEqual([1, 2]);
        expect(onImported).not.toHaveBeenCalled();

        secretsReload.next();
        expect(onImported.mock.calls).toEqual([[importedContent]]);
    });

    it('keeps the loaded decision configs when the import brought no decision configs', () => {
        const onImported = vi.fn(() => true);

        importFile(
            partialImportAnswer({ DecisionConfig: emptyEntityResult, LLMConfig: emptyEntityResult }),
            onImported
        );

        httpMock.expectNone((request) => request.url === DECISION_CONFIGS_URL);
        expect(decisionConfigs.configs().map((config) => config.id)).toEqual([11]);
        expect(onImported.mock.calls).toEqual([[importedContent]]);
    });
});

describe('FlowImportExportService — secrets a node import created or left unbound', () => {
    const CONTENT = { python_node_list: [] } as unknown as GraphContentDto;
    const RESPONSE_WITH_SECRETS = {
        content: CONTENT,
        // The paste response keeps entity types, the Secret entry among them, inside `summary`.
        summary: {
            Secret: {
                total: 2,
                created: { count: 1, items: [{ id: 11, name: 'OPENAI_KEY' }] },
                reused: { count: 1, items: [{ id: 5, name: 'GITHUB_TOKEN' }] },
            },
        },
        skipped: [],
        missing_secrets: [
            {
                entity_type: 'PythonNode',
                name: 'Fetch',
                field: 'python_code',
                secret_name: 'SLACK_TOKEN',
                reason: 'not_found',
            },
        ],
    } as PartialImportResponse;

    /** Every toast in the order shown, by kind; a warning keeps its text so the secrets warning can be told apart. */
    let toasts: string[];
    let secretsReload: Subject<void>;

    function importNodes(response: PartialImportResponse, onImported: ImportedContentHandler): void {
        toasts = [];
        secretsReload = new Subject<void>();
        configureImport({
            answer: () => of(response),
            toast: {
                success: () => toasts.push('success'),
                warning: (message: string) => toasts.push(`warning: ${message}`),
                error: () => toasts.push('error'),
            },
            secretsReload,
        });
        pickNodeFile(onImported);
    }

    function finishSecretsReload(): void {
        secretsReload.next();
        secretsReload.complete();
    }

    afterEach(() => vi.restoreAllMocks());

    it('hands the nodes to the canvas only once the secrets list has reloaded, then warns after the success toast', () => {
        const onImported = vi.fn(() => true);
        importNodes(RESPONSE_WITH_SECRETS, onImported);

        expect(onImported).not.toHaveBeenCalled();
        expect(toasts).toEqual([]);

        finishSecretsReload();

        expect(onImported.mock.calls).toEqual([[CONTENT]]);
        expect(toasts).toHaveLength(2);
        expect(toasts[0]).toBe('success');
        expect(toasts[1]).toContain('OPENAI_KEY');
        expect(toasts[1]).toContain('SLACK_TOKEN');
        expect(toasts[1]).not.toContain('GITHUB_TOKEN');
    });

    it('tells what the import left out between the success toast and the secrets warning', () => {
        const leftOut = { entity_type: 'LLMConfig', entity_id: 4, name: 'My Claude', reason: 'disabled' };
        importNodes({ ...RESPONSE_WITH_SECRETS, skipped: [leftOut] } as PartialImportResponse, () => true);
        finishSecretsReload();

        expect(toasts).toEqual([
            'success',
            expect.stringContaining('My Claude'),
            expect.stringContaining('OPENAI_KEY'),
        ]);
    });

    it('warns about the secrets after the discarded toast when the editor was busy', () => {
        importNodes(RESPONSE_WITH_SECRETS, () => false);
        finishSecretsReload();

        expect(toasts).toHaveLength(2);
        expect(toasts[0]).toMatch(/^warning: /);
        expect(toasts[0]).not.toContain('OPENAI_KEY');
        expect(toasts[1]).toContain('OPENAI_KEY');
    });

    it.each([
        { response: 'carries no secrets', value: { content: CONTENT, summary: {}, skipped: [] } },
        {
            // A reused secret already holds its value: no reload to wait for, nothing to warn about.
            response: 'only reused secrets',
            value: {
                content: CONTENT,
                summary: {
                    Secret: {
                        total: 1,
                        created: { count: 0, items: [] },
                        reused: { count: 1, items: [{ id: 5, name: 'GITHUB_TOKEN' }] },
                    },
                },
                skipped: [],
                missing_secrets: [],
            },
        },
    ])('shows only the success toast, at once, when the response $response', ({ value }) => {
        const onImported = vi.fn(() => true);
        importNodes(value, onImported);

        expect(onImported.mock.calls).toEqual([[CONTENT]]);
        expect(toasts).toEqual(['success']);
    });
});
