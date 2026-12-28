import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { NodeType } from '@shared/models';
import { throwError } from 'rxjs';

import { FlowCopyImportFacadeService } from '../../features/flows/services/flow-copy-import-facade.service';
import { ConfigService } from '../../services/config';
import { ToastService } from '../../services/notifications';
import { NodeModel } from '../core/models/node.model';
import { FlowService } from '../services/flow.service';
import { FlowImportExportService } from './flow-import-export-handler.service';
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
    it('states why the import failed', () => {
        const toastError = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                FlowImportExportService,
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ToastService, useValue: { error: toastError } },
                { provide: FlowSelectionManagerService, useValue: { selectedNodeIds: signal<string[]>([]) } },
                {
                    provide: FlowCopyImportFacadeService,
                    useValue: {
                        partialImport: () =>
                            throwError(
                                () =>
                                    new HttpErrorResponse({
                                        status: 400,
                                        error: {
                                            type: 'client_error',
                                            errors: [
                                                {
                                                    code: 'invalid',
                                                    detail: 'The file is not a node export.',
                                                    attr: null,
                                                    context: null,
                                                },
                                            ],
                                        },
                                    })
                            ),
                    },
                },
            ],
        });
        const fileInput = document.createElement('input');
        vi.spyOn(document, 'createElement').mockReturnValue(fileInput);
        vi.spyOn(fileInput, 'click').mockImplementation(() => undefined);
        const onImported = vi.fn();

        TestBed.inject(FlowImportExportService).onImportNodes(FLOW_ID, onImported);
        // The user picks a file in the dialog the click opened.
        Object.defineProperty(fileInput, 'files', { value: [new File(['{}'], 'nodes.json')] });
        fileInput.dispatchEvent(new Event('change'));

        expect(toastError.mock.calls.map(([message]) => message)).toEqual([
            "Couldn't import the nodes. The file is not a node export.",
        ]);
        expect(onImported).not.toHaveBeenCalled();
        vi.restoreAllMocks();
    });
});
