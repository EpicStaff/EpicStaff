import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActionCode, NodeType } from '@shared/models';

import { provideFakeDialogRef } from '../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { FlowFileAction, FlowFilePermission } from '../../core/models/flow-files.model';
import { NodeModel } from '../../core/models/node.model';
import { FlowService } from '../../services/flow.service';
import { FlowFileAccessStore } from '../../services/flow-file-access.store';
import { FlowReadOnlyService } from '../../services/flow-readonly.service';
import { NodeSaveErrorsStore } from '../../services/node-save-errors.store';
import { UndoRedoService } from '../../services/undo-redo.service';
import { FlowFilesDialogComponent } from './flow-files-dialog.component';

const FLOW_ID = 42;
const { Read, Create, Update, Delete } = ActionCode;

/**
 * The reader's storage: they may edit `reports/` (and `reports/q1.csv` in it) and `finance/` as far as the tree shows,
 * and only view `notes.txt`.
 */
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
                children: [
                    {
                        id: 13,
                        name: 'q1.csv',
                        path: 'reports/q1.csv',
                        type: 'file',
                        children: null,
                        entity_actions_allowed: [Read, Update, Delete],
                    },
                ],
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

/** A storage limit the summary tells of a node; `agent_definition_id` is null when there is no agent page to link. */
interface AccessNote {
    node_type: string;
    id: number;
    node_name: string;
    storage_file: number;
    reference_names: { storage_file: string };
    action: string;
    kind: 'names_visible_in_listing' | 'closed_inside_open';
    agent_definition_id: number | null;
}

/**
 * What the summary says the reader holds per file (a folder: on everything inside it): no Edit on `finance/` (something
 * inside it), though the tree shows Edit on the folder itself, nor on `notes.txt`.
 */
const READER_HOLDS: Readonly<Record<number, FlowFileAction[]>> = {
    12: ['list', 'read', 'update', 'delete'],
    13: ['read', 'update', 'delete'],
    14: ['list', 'read'],
    21: ['list', 'read'],
};

/** `reports/` is used by the saved Python nodes and the agent `Accountant`. */
const USED_BY: Readonly<Record<number, object[]>> = {
    12: [
        { node_type: 'python_node', id: 7, node_name: 'Build report' },
        { node_type: 'python_node', id: 8, node_name: 'Old parser' },
        { node_type: 'agent_node', id: 9, node_name: 'Accountant' },
    ],
};

/** `GET graphs/{id}/storage-access-summary/` as the saved flow (`rows`) answers it. */
function summary(
    rows: FlowFilePermission[],
    surfaceFileRequests: SurfaceFileRequests,
    accessNotes: AccessNote[]
): object {
    return {
        storage_file_permissions: rows.map((row) => ({
            storage_file: row.storage_file,
            reference_names: row.reference_names,
            actions: row.actions,
            entity_actions_allowed: row.storage_file === null ? [] : (READER_HOLDS[row.storage_file] ?? []),
            used_by: row.storage_file === null ? [] : (USED_BY[row.storage_file] ?? []),
        })),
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
        access_notes: accessNotes,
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

/** The row of `reports/q1.csv`, inside the `reports/` row (List and View). */
const q1Row = (actions: FlowFileAction[]): FlowFilePermission => ({
    storage_file: 13,
    actions,
    reference_names: { storage_file: 'reports/q1.csv' },
});

/** What resetting `reports/q1.csv` changes for the agent `Accountant`, as the preview tells it. */
function accountantChange(change: 'gained' | 'lost', actions: FlowFileAction[]): object {
    const q1 = { storage_file: 13, reference_names: { storage_file: 'reports/q1.csv' }, actions };
    return {
        node_type: 'agent_node',
        id: 9,
        node_name: 'Accountant',
        gained: change === 'gained' ? [q1] : [],
        lost: change === 'lost' ? [q1] : [],
    };
}

/** The confirmation dialog and the picker observe their size; jsdom has no ResizeObserver. */
/** A cold TestBed compile of the dialog's import graph can pass Vitest's 5 s default on a busy machine. */
const DIALOG_TEST_TIMEOUT_MS = 20_000;

/** How the summary request is answered when the dialog opens. */
type SummaryAnswer = 'loaded' | 'not answered' | 'failed';

interface OpenOptions {
    requests?: SurfaceFileRequests;
    summaryAnswer?: SummaryAnswer;
    /** The flow's rows, unsaved and as the summary last read them. */
    rows?: FlowFilePermission[];
    accessNotes?: AccessNote[];
}

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('FlowFilesDialogComponent', { timeout: DIALOG_TEST_TIMEOUT_MS }, () => {
    let fixture: ComponentFixture<FlowFilesDialogComponent>;
    let overlay: HTMLElement;
    let http: HttpTestingController;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    /** Opens the dialog on the unsaved flow, by a reader with Edit on the flow, after the editor asked for the summary. */
    function open({
        requests = NO_REQUESTS,
        summaryAnswer = 'loaded',
        rows = FLOW_ROWS,
        accessNotes = [],
    }: OpenOptions = {}): void {
        TestBed.configureTestingModule({
            imports: [FlowFilesDialogComponent],
            providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([]), provideFakeDialogRef()],
        });
        http = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        TestBed.inject(FlowReadOnlyService).bindOpenFlow(signal({ entity_actions_allowed: [Read, Update, Delete] }));
        TestBed.inject(FlowService).setFlow({
            nodes: FLOW_NODES,
            connections: [],
            storageFilePermissions: rows,
        });

        TestBed.inject(FlowFileAccessStore).load(FLOW_ID);
        const summaryRequest = http.expectOne((request) =>
            request.url.endsWith(`graphs/${FLOW_ID}/storage-access-summary/`)
        );
        if (summaryAnswer === 'loaded') summaryRequest.flush(summary(rows, requests, accessNotes));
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
    const flowRows = (): readonly FlowFilePermission[] =>
        TestBed.inject(FlowService).getFlowState().storageFilePermissions;
    const rowOf = (storageFileId: number): FlowFilePermission | undefined =>
        flowRows().find((row) => row.storage_file === storageFileId);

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

    // Giving needs the reader's action (on a folder: on everything inside it, as the summary says, whatever the tree
    // shows of the folder itself). Ticking such a cell does nothing and asks nothing.
    it.each([
        { item: 'file', name: 'notes.txt', storageFileId: 21 },
        { item: 'folder', name: 'finance', storageFileId: 14 },
    ])('gives no Edit on a $item whose Edit the summary does not give the reader', ({ name, storageFileId }) => {
        open();

        cell(name, 'Edit').click();
        fixture.detectChanges();

        expect(rowOf(storageFileId)?.actions).toEqual(['list', 'read']);
        expect(overlay.querySelector('[role="dialog"]')).toBeNull();
    });

    // Taking away is free (no longer frozen); as the reader could not give it back, they confirm first.
    it('takes Edit off a folder whose Edit the reader does not hold, after they confirm', () => {
        open({
            rows: FLOW_ROWS.map((row) =>
                row.storage_file === 14 ? { ...row, actions: ['list', 'read', 'update'] as FlowFileAction[] } : row
            ),
        });

        cell('finance', 'Edit').click();
        fixture.detectChanges();

        const dialog = confirmationDialog();
        expect(text(dialog)).toContain('finance/');
        expect(rowOf(14)?.actions).toEqual(['list', 'read', 'update']);

        button(dialog, 'Remove').click();
        fixture.detectChanges();

        expect(rowOf(14)?.actions).toEqual(['list', 'read']);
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
        const hiddenRows = flowRows().filter((row) => row.storage_file === null);
        expect(hiddenRows).toEqual([FLOW_ROWS[3]]);
    });

    it.each<SummaryAnswer>(['not answered', 'failed'])(
        'offers no cell of a saved row as changeable while the summary is %s',
        (summaryAnswer) => {
            open({ summaryAnswer });

            // Disabled cells or a read-only matrix: either way every cell of the row is a disabled button.
            const reportsCells = Array.from(root().querySelectorAll<HTMLButtonElement>('button[aria-label]')).filter(
                (candidate) => candidate.getAttribute('aria-label')?.startsWith('reports, ')
            );
            expect(reportsCells.length).toBeGreaterThan(0);
            expect(reportsCells.every((reportsCell) => reportsCell.disabled)).toBe(true);

            for (const reportsCell of reportsCells) reportsCell.click();
            fixture.detectChanges();

            expect(flowRows()).toEqual(FLOW_ROWS);
            expect(overlay.querySelector('[role="dialog"]')).toBeNull();
        }
    );

    it('asks before widening a row that nodes use, naming them, and cancelling changes nothing', () => {
        open();

        cell('reports', 'Edit').click();
        fixture.detectChanges();

        const dialog = confirmationDialog();
        expect(text(dialog)).toContain('Give more access to 3 nodes?');
        expect(text(dialog)).toContain(
            'These nodes use "reports/" and will get Edit on it: Build report, Clean up, Accountant.'
        );
        expect(button(dialog, 'Give access')).toBeTruthy();
        // Nothing reaches the flow while the question is open.
        expect(flowRows()).toEqual(FLOW_ROWS);
        expect(TestBed.inject(UndoRedoService).canUndo()).toBe(false);

        button(dialog, 'Cancel').click();
        fixture.detectChanges();

        expect(flowRows()).toEqual(FLOW_ROWS);
        expect(TestBed.inject(UndoRedoService).canUndo()).toBe(false);
        expect(cell('reports', 'Edit').getAttribute('aria-label')).toBe('reports, Edit: unset');
    });

    // ✕ on a row inside a folder resets the item to that folder. One preview request, on the unsaved rows without the
    // row, tells per node what it gains or loses; the dialog names only that, and asks nothing when nothing changes.
    it.each([
        {
            case: 'a node gains: asks, naming what it will get',
            q1Actions: [] as FlowFileAction[],
            preview: { nodes: [accountantChange('gained', ['read'])], has_hidden_changes: false },
            shows: ['Reset q1.csv to reports/?', 'Accountant will get View on it.'],
            answer: 'Reset',
            removed: true,
        },
        {
            case: 'a node loses: asks, naming what it loses; Cancel keeps the row',
            q1Actions: ['read', 'update'] as FlowFileAction[],
            preview: { nodes: [accountantChange('lost', ['update'])], has_hidden_changes: false },
            shows: ['Reset q1.csv to reports/?', 'Accountant loses Edit on it.'],
            answer: 'Cancel',
            removed: false,
        },
        {
            case: "only access the reader can't see changes: asks without naming it",
            q1Actions: [] as FlowFileAction[],
            preview: { nodes: [], has_hidden_changes: true },
            shows: ['Reset q1.csv to reports/?', "It also changes access you can't see."],
            answer: 'Reset',
            removed: true,
        },
        {
            case: 'nothing changes for any node: resets at once, without asking',
            q1Actions: [] as FlowFileAction[],
            preview: { nodes: [], has_hidden_changes: false },
            shows: null,
            answer: null,
            removed: true,
        },
    ])('resetting a row to its folder: $case', ({ q1Actions, preview, shows, answer, removed }) => {
        const rows = [...FLOW_ROWS, q1Row(q1Actions)];
        open({ rows });

        const reset = root().querySelector<HTMLButtonElement>('button[aria-label="Reset q1.csv to reports/"]');
        if (!reset) throw new Error('no reset button for q1.csv');
        reset.click();
        fixture.detectChanges();

        const previewRequest = http.expectOne((request) =>
            request.url.endsWith(`graphs/${FLOW_ID}/storage-access-preview/`)
        );
        expect(previewRequest.request.method).toBe('POST');
        const sent = (previewRequest.request.body as { storage_file_permissions: FlowFilePermission[] })
            .storage_file_permissions;
        expect(
            sent
                .filter((row) => row.storage_file !== null)
                .map(({ storage_file, actions }) => ({ storage_file, actions: [...actions].sort() }))
                .sort((left, right) => (left.storage_file ?? 0) - (right.storage_file ?? 0))
        ).toEqual([
            { storage_file: 12, actions: ['list', 'read'] },
            { storage_file: 14, actions: ['list', 'read'] },
            { storage_file: 21, actions: ['list', 'read'] },
        ]);
        // Nothing reaches the flow before the server has answered.
        expect(flowRows()).toEqual(rows);

        previewRequest.flush(preview);
        fixture.detectChanges();

        if (shows && answer) {
            const dialog = confirmationDialog();
            for (const shown of shows) expect(text(dialog)).toContain(shown);
            button(dialog, answer).click();
            fixture.detectChanges();
        } else {
            expect(overlay.querySelector('[role="dialog"]')).toBeNull();
        }

        expect(rowOf(13) === undefined).toBe(removed);
    });

    it('takes no other change while the server is asked what a removal changes', () => {
        const rows = [...FLOW_ROWS, q1Row([])];
        open({ rows });
        const isPreview = (request: { url: string }): boolean =>
            request.url.endsWith(`graphs/${FLOW_ID}/storage-access-preview/`);

        root().querySelector<HTMLButtonElement>('button[aria-label="Reset q1.csv to reports/"]')?.click();
        fixture.detectChanges();
        // A second ✕ before the first is answered does nothing.
        root().querySelector<HTMLButtonElement>('button[aria-label="Remove notes.txt"]')?.click();
        fixture.detectChanges();

        const previews = http.match(isPreview);
        expect(previews).toHaveLength(1);
        expect(flowRows()).toEqual(rows);

        previews[0].flush({ nodes: [], has_hidden_changes: false });
        fixture.detectChanges();

        expect(rowOf(13)).toBeUndefined();
        expect(rowOf(21)).toBeDefined();

        // Once answered, the dialog takes changes again.
        root().querySelector<HTMLButtonElement>('button[aria-label="Remove notes.txt"]')?.click();
        fixture.detectChanges();
        expect(http.match(isPreview)).toHaveLength(1);
    });

    it("warns of what nodes on the canvas ask for and the flow gives nothing or less of, in the node note's table", () => {
        // `Accountant` asks for `invoices/` (given nothing), for a `salaries.xlsx` the hidden row shares a name with (a
        // hidden row gives nothing), for `reports/` (given List and View of List, View and Edit) and for
        // `reports/q1.csv`, which its own row closes inside the open `reports/`; the task node `Write summary` the
        // summary still lists is no longer on the canvas.
        open({
            rows: [...FLOW_ROWS, q1Row([])],
            requests: {
                agent: [
                    ...TWO_REQUESTS.agent,
                    {
                        storage_file: 33,
                        reference_names: { storage_file: 'salaries.xlsx' },
                        requested_actions: ['read'],
                        given_actions: [],
                    },
                    {
                        storage_file: 12,
                        reference_names: { storage_file: 'reports/' },
                        requested_actions: ['list', 'read', 'update'],
                        given_actions: ['list', 'read'],
                    },
                    {
                        storage_file: 13,
                        reference_names: { storage_file: 'reports/q1.csv' },
                        requested_actions: ['read'],
                        given_actions: [],
                    },
                ],
                task: TWO_REQUESTS.task,
            },
        });

        const section = Array.from(root().querySelectorAll<HTMLElement>('app-warning-note')).find((note) =>
            text(note).includes('Asked by nodes, not fully given by this flow')
        );
        if (!section) throw new Error('no warning of what nodes ask for');
        expect(text(section)).toContain('Asked by nodes, not fully given by this flow (4)');
        // The table starts collapsed.
        const closedToggle = section.querySelector<HTMLElement>('[aria-expanded="false"]');
        if (!closedToggle) throw new Error('the table does not start collapsed');
        closedToggle.click();
        fixture.detectChanges();
        const headers = Array.from(section.querySelectorAll('table thead th')).map(text);
        expect(headers).toEqual(['Resource', 'Asked by', 'Asks for']);
        // Each row's four permission slots, List, View, Edit and Delete: null when not asked.
        const shown = Object.fromEntries(
            Array.from(section.querySelectorAll<HTMLTableRowElement>('table tbody tr')).map((row) => {
                const cells = Array.from(row.querySelectorAll('td'));
                const slots = Array.from(row.querySelectorAll<HTMLElement>('.permission-slot')).map((slot) => {
                    const icon = slot.querySelector('[role="img"]');
                    if (!icon) return null;
                    return {
                        label: icon.getAttribute('aria-label'),
                        given: slot.classList.contains('permission-slot--given'),
                    };
                });
                return [text(cells[0]), { askedBy: text(cells[1]), slots }];
            })
        );
        const missing = (label: string) => ({ label: `${label} — the flow does not give it`, given: false });
        const given = (label: string) => ({ label: `${label} — the flow gives it`, given: true });
        expect(shown).toEqual({
            'invoices/': { askedBy: 'Accountant', slots: [null, missing('View'), missing('Edit'), null] },
            'salaries.xlsx': { askedBy: 'Accountant', slots: [null, missing('View'), null, null] },
            'reports/': { askedBy: 'Accountant', slots: [given('List'), given('View'), missing('Edit'), null] },
            'reports/q1.csv': { askedBy: 'Accountant', slots: [null, missing('View'), null, null] },
        });
        expect(text(section)).not.toContain('Write summary');
    });

    it('shows no access notes when the summary has none', () => {
        open();

        expect(text(root()).toLowerCase()).not.toContain('access note');
    });

    it('lists each access note with its node and path, linking to the agent page only when there is one to link', () => {
        open({
            accessNotes: [
                {
                    node_type: 'agent_node',
                    id: 9,
                    node_name: 'Accountant',
                    storage_file: 41,
                    reference_names: { storage_file: 'docs/drafts/' },
                    action: 'list',
                    kind: 'names_visible_in_listing',
                    agent_definition_id: 3,
                },
                {
                    node_type: 'python_node',
                    id: 7,
                    node_name: 'Build report',
                    storage_file: 42,
                    reference_names: { storage_file: 'docs/private/keep.txt' },
                    action: 'read',
                    kind: 'closed_inside_open',
                    agent_definition_id: null,
                },
            ],
        });

        // Collapsed at first: the bar opens the list.
        const bar = Array.from(root().querySelectorAll<HTMLElement>('button, summary')).find((candidate) =>
            text(candidate).includes('2 access notes')
        );
        if (!bar) throw new Error('no access notes bar');
        bar.click();
        fixture.detectChanges();

        const noteOf = (path: string): HTMLElement => {
            const found = Array.from(root().querySelectorAll<HTMLElement>('li')).find((item) =>
                text(item).includes(path)
            );
            if (!found) throw new Error(`no access note on ${path}`);
            return found;
        };
        const listingNote = noteOf('docs/drafts/');
        expect(text(listingNote)).toContain('Accountant');
        expect(Array.from(listingNote.querySelectorAll('a')).map((link) => link.getAttribute('href') ?? '')).toEqual([
            expect.stringContaining('agentId=3'),
        ]);

        const closedNote = noteOf('docs/private/keep.txt');
        expect(text(closedNote)).toContain('Build report');
        expect(closedNote.querySelector('a')).toBeNull();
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
