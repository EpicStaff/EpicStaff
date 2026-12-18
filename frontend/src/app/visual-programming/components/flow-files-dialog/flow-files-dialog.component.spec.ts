import { DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, NodeType } from '@shared/models';

import { FlowFilePermission } from '../../core/models/flow-files.model';
import { NodeModel } from '../../core/models/node.model';
import { FlowService } from '../../services/flow.service';
import { FlowFileAccessStore } from '../../services/flow-file-access.store';
import { FlowReadOnlyService } from '../../services/flow-readonly.service';
import { NodeSaveErrorsStore } from '../../services/node-save-errors.store';
import { UndoRedoService } from '../../services/undo-redo.service';
import { FlowFilesDialogComponent } from './flow-files-dialog.component';

const FLOW_ID = 42;
const { Read, Create, Update, Delete } = ActionCode;

/** The reader's storage: they may edit `reports/` and `finance/` as far as the tree shows, and only view `notes.txt`. */
const STORAGE_TREE = {
    path: '',
    truncated: false,
    tree: {
        id: null,
        name: '',
        path: '',
        type: 'folder',
        children: [
            {
                id: 12,
                name: 'reports',
                path: 'reports/',
                type: 'folder',
                children: [],
                entity_actions_allowed: [Read, Create, Update, Delete],
            },
            {
                id: 14,
                name: 'finance',
                path: 'finance/',
                type: 'folder',
                children: [],
                entity_actions_allowed: [Read, Create, Update],
            },
            {
                id: 21,
                name: 'notes.txt',
                path: 'notes.txt',
                type: 'file',
                children: null,
                entity_actions_allowed: [Read],
            },
        ],
    },
};

/** The unsaved flow's rows; `salaries.xlsx` is a file the reader can't see. */
const FLOW_ROWS: FlowFilePermission[] = [
    { storage_file: 12, actions: ['list', 'read'], reference_names: { storage_file: 'reports/' } },
    { storage_file: 14, actions: ['list', 'read'], reference_names: { storage_file: 'finance/' } },
    { storage_file: 21, actions: ['list', 'read'], reference_names: { storage_file: 'notes.txt' } },
    { storage_file: null, actions: ['read'], reference_names: { storage_file: 'salaries.xlsx' } },
];

function codeNode(
    type: NodeType.PYTHON | NodeType.WEBHOOK_TRIGGER,
    id: string,
    backendId: number | null,
    name: string,
    picks: number[]
): NodeModel {
    return {
        id,
        backendId,
        nodeUuid: id,
        type,
        node_name: name,
        data: {},
        test_input: {},
        position: { x: 0, y: 0 },
        ports: null,
        size: { width: 200, height: 100 },
        input_map: {},
        output_variable_path: null,
        graphStorageFilePermissions: picks,
    } as unknown as NodeModel;
}

/**
 * The unsaved canvas: `Build report` (saved) and `Clean up` (new, not saved yet) pick `reports/`; `Old parser` picked
 * it when the flow was saved and no longer does.
 */
const FLOW_NODES: NodeModel[] = [
    codeNode(NodeType.PYTHON, 'python-build', 7, 'Build report', [12]),
    codeNode(NodeType.PYTHON, 'python-old', 8, 'Old parser', [21]),
    codeNode(NodeType.WEBHOOK_TRIGGER, 'webhook-clean', null, 'Clean up', [12]),
    {
        id: 'agent-accountant',
        backendId: 9,
        nodeUuid: 'agent-accountant',
        type: NodeType.AGENT,
        node_name: 'Accountant',
        data: { name: 'Accountant', agent_definition: 3, surface_list: [5], inline_surface: null, tasks: [] },
        position: { x: 0, y: 0 },
        ports: null,
        size: { width: 200, height: 100 },
        input_map: {},
        output_variable_path: null,
    } as unknown as NodeModel,
];

interface SurfaceFileRequest {
    storage_file: number;
    reference_names: { storage_file: string };
    requested_actions: string[];
    given_actions: string[];
}

/** The surface file requests of the agent node `Accountant` and of the task node `Write summary`. */
interface SurfaceFileRequests {
    agent: SurfaceFileRequest[];
    task: SurfaceFileRequest[];
}

/**
 * `GET graphs/{id}/storage-access-summary/` as the saved flow answers it: the reader holds no Edit on `finance/`
 * (something inside it) nor on `notes.txt`; `reports/` is used by the saved Python nodes and the agent `Accountant`.
 */
function summary(surfaceFileRequests: SurfaceFileRequests): object {
    return {
        storage_file_permissions: [
            {
                storage_file: 12,
                reference_names: { storage_file: 'reports/' },
                actions: ['list', 'read'],
                entity_actions_allowed: ['list', 'read', 'update', 'delete'],
                used_by: [
                    { node_type: 'python_node', id: 7, node_name: 'Build report' },
                    { node_type: 'python_node', id: 8, node_name: 'Old parser' },
                    { node_type: 'agent_node', id: 9, node_name: 'Accountant' },
                ],
            },
            {
                storage_file: 14,
                reference_names: { storage_file: 'finance/' },
                actions: ['list', 'read'],
                entity_actions_allowed: ['list', 'read'],
                used_by: [],
            },
            {
                storage_file: 21,
                reference_names: { storage_file: 'notes.txt' },
                actions: ['list', 'read'],
                entity_actions_allowed: ['list', 'read'],
                used_by: [],
            },
            {
                storage_file: null,
                reference_names: { storage_file: 'salaries.xlsx' },
                actions: ['read'],
                entity_actions_allowed: [],
                used_by: [],
            },
        ],
        nodes: [
            {
                node_type: 'agent_node',
                id: 9,
                node_name: 'Accountant',
                is_file_access_locked: false,
                surface_file_requests: surfaceFileRequests.agent,
            },
            {
                node_type: 'task_node',
                id: 10,
                node_name: 'Write summary',
                is_file_access_locked: false,
                surface_file_requests: surfaceFileRequests.task,
            },
        ],
    };
}

const NO_REQUESTS: SurfaceFileRequests = { agent: [], task: [] };

/** One request per agent and task node, each for a file the flow does not list. */
const TWO_REQUESTS: SurfaceFileRequests = {
    agent: [
        {
            storage_file: 31,
            reference_names: { storage_file: 'invoices/' },
            requested_actions: ['read', 'update'],
            given_actions: [],
        },
    ],
    task: [
        {
            storage_file: 32,
            reference_names: { storage_file: 'archive/' },
            requested_actions: ['read'],
            given_actions: [],
        },
    ],
};

/** The confirmation dialog and the picker observe their size; jsdom has no ResizeObserver. */
/** A cold TestBed compile of the dialog's import graph can pass Vitest's 5 s default on a busy machine. */
const DIALOG_TEST_TIMEOUT_MS = 20_000;

/** How the summary request is answered when the dialog opens. */
type SummaryAnswer = 'loaded' | 'not answered' | 'failed';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('FlowFilesDialogComponent', { timeout: DIALOG_TEST_TIMEOUT_MS }, () => {
    let fixture: ComponentFixture<FlowFilesDialogComponent>;
    let overlay: HTMLElement;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** Opens the dialog on the unsaved flow, by a reader with Edit on the flow, after the editor asked for the summary. */
    function open(
        surfaceFileRequests: SurfaceFileRequests = NO_REQUESTS,
        summaryAnswer: SummaryAnswer = 'loaded'
    ): void {
        TestBed.configureTestingModule({
            imports: [FlowFilesDialogComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideRouter([]),
                { provide: DialogRef, useValue: { close: vi.fn() } as unknown as DialogRef },
            ],
        });
        const http = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        TestBed.inject(FlowReadOnlyService).bindOpenFlow(signal({ entity_actions_allowed: [Read, Update, Delete] }));
        TestBed.inject(FlowService).setFlow({
            nodes: FLOW_NODES,
            connections: [],
            storageFilePermissions: FLOW_ROWS,
        });

        TestBed.inject(FlowFileAccessStore).load(FLOW_ID);
        const summaryRequest = http.expectOne((request) =>
            request.url.endsWith(`graphs/${FLOW_ID}/storage-access-summary/`)
        );
        if (summaryAnswer === 'loaded') summaryRequest.flush(summary(surfaceFileRequests));
        if (summaryAnswer === 'failed') {
            summaryRequest.flush({ detail: 'Server error' }, { status: 500, statusText: 'Server Error' });
        }

        fixture = TestBed.createComponent(FlowFilesDialogComponent);
        fixture.detectChanges();
        for (const request of http.match((candidate) => candidate.url.endsWith('storage/tree/'))) {
            request.flush(STORAGE_TREE);
        }
        fixture.detectChanges();
    }

    const root = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const text = (element: Element | null): string => (element?.textContent ?? '').replace(/\s+/g, ' ').trim();

    function cell(name: string, column: string): HTMLButtonElement {
        const found = Array.from(root().querySelectorAll<HTMLButtonElement>('button[aria-label]')).find((button) =>
            button.getAttribute('aria-label')?.startsWith(`${name}, ${column}:`)
        );
        if (!found) throw new Error(`no ${column} cell for ${name}`);
        return found;
    }

    function confirmationDialog(): HTMLElement {
        const dialog = Array.from(overlay.querySelectorAll<HTMLElement>('[role="dialog"]')).at(-1);
        if (!dialog) throw new Error('no confirmation dialog');
        return dialog;
    }

    function button(container: HTMLElement, label: string): HTMLButtonElement {
        const found = Array.from(container.querySelectorAll<HTMLButtonElement>('button')).find(
            (candidate) => text(candidate) === label
        );
        if (!found) throw new Error(`no button "${label}"`);
        return found;
    }

    it.each([
        { item: 'file', name: 'notes.txt', reason: 'Your role lacks Edit on this file.' },
        { item: 'folder', name: 'finance', reason: 'Your role lacks Edit on this folder or on something inside it.' },
    ])('freezes the Edit cell of a $item whose Edit the summary does not give the reader', ({ name, reason }) => {
        open();

        const edit = cell(name, 'Edit');

        expect(edit.disabled).toBe(true);
        expect(edit.getAttribute('aria-label')).toBe(`${name}, Edit: unset. ${reason}`);
    });

    it('lists a row of a file the reader cannot see by its name, with a lock, and offers no way to remove it', () => {
        open();

        expect(text(root())).toContain('salaries.xlsx');
        expect(root().querySelectorAll('[aria-label="You don\'t have access to this file"]')).toHaveLength(1);
        expect(root().querySelector('[aria-label="Remove salaries.xlsx"]')).toBeNull();
        expect(root().querySelector('[aria-label="Remove notes.txt"]')).not.toBeNull();

        button(root(), 'Clear').click();
        fixture.detectChanges();

        expect(text(root())).toContain('salaries.xlsx');
        const hiddenRows = TestBed.inject(FlowService)
            .getFlowState()
            .storageFilePermissions.filter((row) => row.storage_file === null);
        expect(hiddenRows).toEqual([FLOW_ROWS[3]]);
    });

    it.each<SummaryAnswer>(['not answered', 'failed'])(
        'offers no cell of a saved row as changeable while the summary is %s',
        (summaryAnswer) => {
            open(NO_REQUESTS, summaryAnswer);

            // Disabled cells or a read-only matrix: either way every cell of the row is a disabled button.
            const reportsCells = Array.from(root().querySelectorAll<HTMLButtonElement>('button[aria-label]')).filter(
                (candidate) => candidate.getAttribute('aria-label')?.startsWith('reports, ')
            );
            expect(reportsCells.length).toBeGreaterThan(0);
            expect(reportsCells.every((reportsCell) => reportsCell.disabled)).toBe(true);

            for (const reportsCell of reportsCells) reportsCell.click();
            fixture.detectChanges();

            expect(TestBed.inject(FlowService).getFlowState().storageFilePermissions).toEqual(FLOW_ROWS);
            expect(overlay.querySelector('[role="dialog"]')).toBeNull();
        }
    );

    it('asks before widening a row that nodes use, naming them, and cancelling changes nothing', () => {
        open();
        const flowService = TestBed.inject(FlowService);

        cell('reports', 'Edit').click();
        fixture.detectChanges();

        const dialog = confirmationDialog();
        expect(text(dialog)).toContain('Give more access to 3 nodes?');
        expect(text(dialog)).toContain(
            'These nodes use "reports/" and will get Edit on it: Build report, Clean up, Accountant.'
        );
        expect(button(dialog, 'Give access')).toBeTruthy();
        // Nothing reaches the flow while the question is open.
        expect(flowService.getFlowState().storageFilePermissions).toEqual(FLOW_ROWS);
        expect(TestBed.inject(UndoRedoService).canUndo()).toBe(false);

        button(dialog, 'Cancel').click();
        fixture.detectChanges();

        expect(flowService.getFlowState().storageFilePermissions).toEqual(FLOW_ROWS);
        expect(TestBed.inject(UndoRedoService).canUndo()).toBe(false);
        expect(cell('reports', 'Edit').getAttribute('aria-label')).toBe('reports, Edit: unset');
    });

    it('lists what agents on the canvas ask for and the visible rows do not give; a hidden row gives nothing', () => {
        // `Accountant` asks for `invoices/` and for a `salaries.xlsx` the hidden row shares a name with; the task node
        // `Write summary` the summary still lists is no longer on the canvas.
        open({
            agent: [
                ...TWO_REQUESTS.agent,
                {
                    storage_file: 33,
                    reference_names: { storage_file: 'salaries.xlsx' },
                    requested_actions: ['read'],
                    given_actions: [],
                },
            ],
            task: TWO_REQUESTS.task,
        });

        const section = text(root().querySelector('details'));
        expect(section).toContain('Asked by agents, not given by this flow (2)');
        expect(section).toContain('invoices/');
        expect(section).toContain('salaries.xlsx');
        expect(section).toContain('Accountant');
        expect(section).not.toContain('archive/');
        expect(section).not.toContain('Write summary');
    });

    it('shows the refusal of a save of the flow', () => {
        open();
        const refusal =
            'You can\'t give this flow Edit on the folder "reports/": your role lacks Edit on something inside it.';

        TestBed.inject(NodeSaveErrorsStore).setFlowRefusal(refusal);
        fixture.detectChanges();

        expect(text(root())).toContain(refusal);
    });
});
