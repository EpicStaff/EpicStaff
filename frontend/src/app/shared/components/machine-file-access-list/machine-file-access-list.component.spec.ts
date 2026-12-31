import { OverlayContainer } from '@angular/cdk/overlay';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ActionCode, CatalogResponse } from '@shared/models';
import { Observable, of, throwError } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { ConfirmationDialogData } from '../cofirm-dialog';
import { SelectDropdownComponent } from '../select-dropdown/select-dropdown.component';
import {
    MachineFileAccessListComponent,
    MachineFileAccessReset,
    MachineFileAccessRow,
    MachineFileTreeNode,
} from './machine-file-access-list.component';

const { Read, Create, Update, Delete } = ActionCode;
const ALL_ACTIONS = [Read, Create, Update, Delete];

/** The action labels of the permissions catalog (the backend's `rbac/access/catalog.py`). */
const CATALOG = {
    actions: [
        { code: ActionCode.Read, label: 'View', bit: 1 },
        { code: ActionCode.Create, label: 'Create', bit: 2 },
        { code: ActionCode.Update, label: 'Edit', bit: 4 },
        { code: ActionCode.Delete, label: 'Delete', bit: 8 },
    ],
    resource_types: [],
} as unknown as CatalogResponse;

/** A cold compile of the confirmation dialog's import graph can pass Vitest's 5 s default on a busy machine. */
const TEST_TIMEOUT_MS = 20_000;

let catalogRequest: () => Observable<CatalogResponse>;

beforeEach(() => {
    catalogRequest = () => of(CATALOG);
    TestBed.configureTestingModule({
        providers: [{ provide: PermissionsService, useValue: { loadCatalog: () => catalogRequest() } }],
    });
});

/**
 * All visible. `report.csv` (View, Edit, Delete), `hr/` (View and Edit, no Create), `notes.txt` (View only);
 * `finance/` and everything in it with every action, except `finance/budget.csv` (View only).
 */
const TREE: MachineFileTreeNode[] = [
    {
        id: 10,
        name: 'hr',
        path: 'hr/',
        type: 'folder',
        entity_actions_allowed: [Read, Update],
        children: [{ id: 11, name: 'plan.csv', path: 'hr/plan.csv', type: 'file', entity_actions_allowed: [Read] }],
    },
    { id: 12, name: 'report.csv', path: 'report.csv', type: 'file', entity_actions_allowed: [Read, Update, Delete] },
    { id: 13, name: 'notes.txt', path: 'notes.txt', type: 'file', entity_actions_allowed: [Read] },
    {
        id: 20,
        name: 'finance',
        path: 'finance/',
        type: 'folder',
        entity_actions_allowed: ALL_ACTIONS,
        children: [
            {
                id: 21,
                name: 'q1',
                path: 'finance/q1/',
                type: 'folder',
                entity_actions_allowed: ALL_ACTIONS,
                children: [
                    {
                        id: 26,
                        name: 'summary.csv',
                        path: 'finance/q1/summary.csv',
                        type: 'file',
                        entity_actions_allowed: ALL_ACTIONS,
                    },
                ],
            },
            {
                id: 22,
                name: 'budget.csv',
                path: 'finance/budget.csv',
                type: 'file',
                entity_actions_allowed: [Read],
            },
            {
                id: 23,
                name: 'archive',
                path: 'finance/archive/',
                type: 'folder',
                entity_actions_allowed: ALL_ACTIONS,
                children: [
                    {
                        id: 24,
                        name: '2020',
                        path: 'finance/archive/2020/',
                        type: 'folder',
                        entity_actions_allowed: ALL_ACTIONS,
                        children: [
                            {
                                id: 25,
                                name: 'old.csv',
                                path: 'finance/archive/2020/old.csv',
                                type: 'file',
                                entity_actions_allowed: ALL_ACTIONS,
                            },
                        ],
                    },
                ],
            },
        ],
    },
];

function row(storageFile: number | null, access: Partial<MachineFileAccessRow> = {}): MachineFileAccessRow {
    return {
        storage_file: storageFile,
        can_list: 'unset',
        can_view: 'unset',
        can_edit: 'unset',
        can_delete: 'unset',
        ...access,
    };
}

const HIDDEN_ROW: MachineFileAccessRow = {
    ...row(null, { can_view: 'allow', can_edit: 'deny' }),
    reference_names: { storage_file: 'salaries.xlsx' },
};

interface Rendered {
    fixture: ComponentFixture<MachineFileAccessListComponent>;
    host: HTMLElement;
    emitted: MachineFileAccessRow[][];
}

function render(
    rows: MachineFileAccessRow[],
    inputs: Partial<{
        states: 'allow-deny' | 'allow-only';
        readonly: boolean;
        refusal: string;
        pathsDecidedByHiddenRows: string[];
        resetQuestion: (reset: MachineFileAccessReset) => ConfirmationDialogData;
    }> = {}
): Rendered {
    const fixture = TestBed.createComponent(MachineFileAccessListComponent);
    fixture.componentRef.setInput('rows', rows);
    fixture.componentRef.setInput('fileTree', TREE);
    for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
    const emitted: MachineFileAccessRow[][] = [];
    fixture.componentInstance.rowsChange.subscribe((next) => {
        emitted.push(next);
        fixture.componentRef.setInput('rows', next);
        fixture.detectChanges();
    });
    fixture.detectChanges();
    return { fixture, host: fixture.nativeElement as HTMLElement, emitted };
}

const text = (element: Element | null): string => (element?.textContent ?? '').replace(/\s+/g, ' ').trim();

function cell(host: HTMLElement, name: string, column: string): HTMLButtonElement {
    const found = Array.from(host.querySelectorAll<HTMLButtonElement>('.perm-cell')).find((button) =>
        button.getAttribute('aria-label')?.startsWith(`${name}, ${column}:`)
    );
    if (!found) throw new Error(`no ${column} cell for ${name}`);
    return found;
}

/** The state a cell shows, its own or inherited: read from its label `<name>, <column>: <state>…`. */
function shownState(host: HTMLElement, name: string, column: string): string {
    const label = Array.from(host.querySelectorAll('[aria-label]'))
        .map((element) => element.getAttribute('aria-label') ?? '')
        .find((candidate) => candidate.startsWith(`${name}, ${column}:`));
    const state = label && /: (allow|deny|unset)\b/.exec(label);
    if (!state) throw new Error(`no ${column} state shown for ${name}`);
    return state[1];
}

/** The row of a visible file or folder, by the name it shows. */
function rowOf(host: HTMLElement, name: string): HTMLElement {
    const found = Array.from(host.querySelectorAll<HTMLElement>('.file-row:not(.file-row--hidden)')).find(
        (candidate) => text(candidate.querySelector('.file-row__name')) === name
    );
    if (!found) throw new Error(`no row ${name}`);
    return found;
}

/** The hover texts on the element and on what holds it (a disabled button gets no mouse events). */
function hoverTexts(fixture: ComponentFixture<MachineFileAccessListComponent>, element: Element): string[] {
    return fixture.debugElement
        .queryAll(By.directive(MatTooltip))
        .filter((holder) => holder.nativeElement === element || holder.nativeElement.contains(element))
        .map((holder) => holder.injector.get(MatTooltip).message);
}

function click(host: HTMLElement, selector: string): void {
    const button = host.querySelector<HTMLButtonElement>(selector);
    if (!button) throw new Error(`no ${selector}`);
    button.click();
}

function clickText(host: HTMLElement, text: string): void {
    const button = Array.from(host.querySelectorAll<HTMLButtonElement>('button')).find(
        (candidate) => candidate.textContent?.trim() === text
    );
    if (!button) throw new Error(`no button "${text}"`);
    button.click();
}

function confirmationDialog(): HTMLElement | null {
    return TestBed.inject(OverlayContainer).getContainerElement().querySelector<HTMLElement>('[role="dialog"]');
}

async function settle(fixture: ComponentFixture<MachineFileAccessListComponent>): Promise<void> {
    fixture.detectChanges();
    await fixture.whenStable();
}

function answerConfirmation(answer: 'confirm' | 'cancel'): void {
    confirmationDialog()?.querySelector<HTMLElement>(`[data-test="confirm-dialog-${answer}-button"]`)?.click();
}

/** A host's reset question, as the agent page asks it: it names the item being reset. */
const RESET_QUESTION = (reset: MachineFileAccessReset): ConfirmationDialogData => ({
    title: `Reset ${reset.itemName}?`,
    message: `${reset.itemName} changes in this surface.`,
    confirmText: 'Reset',
    cancelText: 'Cancel',
    type: 'warning',
});

function pickerOf(fixture: ComponentFixture<MachineFileAccessListComponent>): SelectDropdownComponent {
    return fixture.debugElement.query(By.directive(SelectDropdownComponent))
        .componentInstance as SelectDropdownComponent;
}

// jsdom has no ResizeObserver; the picker's overflow tooltip and the confirmation dialog need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('MachineFileAccessListComponent', { timeout: TEST_TIMEOUT_MS }, () => {
    it('cycles a cell the reader may allow through allow, deny and unset, asking nothing', () => {
        const { host, emitted } = render([row(12)]);

        for (let click = 0; click < 3; click++) cell(host, 'report.csv', 'Edit').click();

        expect(emitted.map((rows) => rows[0].can_edit)).toEqual(['allow', 'deny', 'unset']);
        expect(confirmationDialog()).toBeNull();
    });

    // The folders a picked file sits in count as picked folders.
    it.each([
        { case: 'one file', rows: [row(12)], label: '1 file selected' },
        { case: 'one file in one folder', rows: [row(22)], label: '1 folder selected (1 file total)' },
        { case: 'two files in four folders', rows: [row(26), row(25)], label: '4 folders selected (2 files total)' },
    ])('sums up the picked items in the picker with singular or plural words: $case', ({ rows, label }) => {
        const { host } = render(rows);

        expect(text(host.querySelector('[aria-haspopup="listbox"]'))).toBe(label);
    });

    it.each([
        { case: 'Edit on a file without Edit', name: 'notes.txt', column: 'Edit', missing: 'Edit on this file' },
        {
            case: 'Delete on a file without Delete',
            name: 'notes.txt',
            column: 'Delete',
            missing: 'Delete on this file',
        },
        { case: 'Edit on a folder without Create', name: 'hr', column: 'Edit', missing: 'Create on this folder' },
    ])('greys ticking $case, names what is missing, and never allows it', ({ name, column, missing }) => {
        const { host, emitted } = render([row(13), row(10)]);
        const greyed = cell(host, name, column);
        expect(greyed.classList).toContain('perm-cell--greyed');
        expect(greyed.getAttribute('aria-label')).toBe(`${name}, ${column}: unset. Allowing it needs your ${missing}`);

        greyed.click();

        const field = column === 'Edit' ? 'can_edit' : 'can_delete';
        const index = name === 'hr' ? 1 : 0;
        expect(emitted.map((rows) => rows[index][field])).not.toContain('allow');
    });

    it('names what is missing by its action code when the permissions catalog is unavailable', () => {
        catalogRequest = () => throwError(() => new Error('catalog failed'));
        const { host } = render([row(13)]);

        expect(cell(host, 'notes.txt', 'Edit').getAttribute('aria-label')).toBe(
            'notes.txt, Edit: unset. Allowing it needs your update on this file'
        );
    });

    it.each(['allow-deny', 'allow-only'] as const)(
        'in %s mode, unticks an allow the reader could not tick back only after they confirm',
        async (states) => {
            // The reader holds View on finance/budget.csv, not Edit.
            const { fixture, host, emitted } = render([row(22, { can_edit: 'allow' })], { states });
            const edit = cell(host, 'budget.csv', 'Edit');
            expect(edit.disabled).toBe(false);
            expect(edit.classList).not.toContain('perm-cell--greyed');

            edit.click();
            fixture.detectChanges();
            await fixture.whenStable();

            const dialog = confirmationDialog();
            expect(text(dialog)).toContain('Remove Edit on finance/budget.csv?');
            expect(text(dialog)).toContain("You don't hold Edit there, so you won't be able to give it back.");
            // Both editors autosave: nothing is sent while the question is open.
            expect(emitted).toEqual([]);

            dialog?.querySelector<HTMLElement>('[data-test="confirm-dialog-cancel-button"]')?.click();
            fixture.detectChanges();
            await fixture.whenStable();

            expect(emitted).toEqual([]);
            expect(shownState(host, 'budget.csv', 'Edit')).toBe('allow');

            cell(host, 'budget.csv', 'Edit').click();
            fixture.detectChanges();
            await fixture.whenStable();
            confirmationDialog()?.querySelector<HTMLElement>('[data-test="confirm-dialog-confirm-button"]')?.click();
            fixture.detectChanges();
            await fixture.whenStable();

            expect(emitted).toHaveLength(1);
            expect(emitted[0][0].can_edit).not.toBe('allow');
        }
    );

    it.each([
        { case: 'its cell is clicked', act: (host: HTMLElement) => cell(host, 'notes.txt', 'Edit').click() },
        { case: '"Clear" is clicked', act: (host: HTMLElement) => clickText(host, 'Clear') },
        {
            case: 'its column is toggled',
            act: (host: HTMLElement) => click(host, '[aria-label^="Edit for all files"]'),
        },
    ])('keeps a deny the reader could not clear when $case, asking nothing', ({ act }) => {
        // Clearing a deny gives what it held back; the reader lacks Edit on notes.txt.
        const { host, emitted } = render([row(13, { can_edit: 'deny' })]);
        expect(cell(host, 'notes.txt', 'Edit').classList).toContain('perm-cell--greyed');

        act(host);

        expect(emitted.map((rows) => rows[0].can_edit).every((state) => state === 'deny')).toBe(true);
        expect(shownState(host, 'notes.txt', 'Edit')).toBe('deny');
        expect(confirmationDialog()).toBeNull();
    });

    it('offers ✕ on a row holding a deny only to a reader who could clear that deny', () => {
        // Removing a row clears its denies, which gives. The reader holds Edit on report.csv, not on notes.txt.
        const { host, emitted } = render([row(13, { can_edit: 'deny' }), row(12, { can_edit: 'deny' })]);

        expect(host.querySelector('button[aria-label="Remove notes.txt"]:not(:disabled)')).toBeNull();

        click(host, 'button[aria-label="Remove report.csv"]:not(:disabled)');

        expect(emitted).toEqual([[row(13, { can_edit: 'deny' })]]);
    });

    it('"Select all" allows only what the reader may allow', () => {
        const { host, emitted } = render([row(13), row(12)]);

        clickText(host, 'Select all');

        expect(emitted[0].map((item) => [item.can_view, item.can_edit, item.can_delete])).toEqual([
            ['allow', 'unset', 'unset'],
            ['allow', 'allow', 'allow'],
        ]);
    });

    it("tells what a folder's Edit and Delete give; a file row has no List", () => {
        const { fixture, host } = render([row(20), row(22)]);
        const file = rowOf(host, 'budget.csv');

        expect(cell(host, 'finance', 'List').disabled).toBe(false);
        expect(text(file)).toContain('–');
        expect(file.querySelector('button.perm-cell[aria-label^="budget.csv, List:"]:not([disabled])')).toBeNull();

        expect(hoverTexts(fixture, cell(host, 'finance', 'Edit'))).toContain('Change and add files anywhere inside');
        expect(hoverTexts(fixture, cell(host, 'finance', 'Delete'))).toContain(
            'Delete files anywhere inside; files closed below stay'
        );
        expect(hoverTexts(fixture, cell(host, 'budget.csv', 'Edit'))).not.toContain(
            'Change and add files anywhere inside'
        );
    });

    describe.each(['allow-deny', 'allow-only'] as const)('how folder rules are explained, in %s mode', (states) => {
        it('explains the folder rule once, on the Resource header, and on no folder row', () => {
            const { fixture, host } = render([row(20, { can_view: 'allow' }), row(21), row(26)], { states });
            const head = host.querySelector('.file-table__head');
            const headHoverTexts = fixture.debugElement
                .queryAll(By.directive(MatTooltip))
                .filter((holder) => head?.contains(holder.nativeElement))
                .map((holder) => holder.injector.get(MatTooltip).message);

            expect(headHoverTexts).toContain(
                'Ticks on a folder apply to everything inside it, also to files added later. ' +
                    'A row inside a folder decides for its own file or folder and what lies inside it.'
            );
            for (const name of ['finance', 'q1']) {
                expect(text(rowOf(host, name))).not.toContain('Covers everything inside');
            }
        });

        it.each([
            {
                case: 'a visible row deep inside allows what the folder does not',
                rows: [row(20, { can_view: 'allow' }), row(25, { can_view: 'allow', can_edit: 'allow' })],
                tagged: ['finance'],
                untagged: [],
            },
            {
                case: 'every visible row inside has the same ticks as the folder',
                rows: [row(20, { can_view: 'allow' }), row(21, { can_view: 'allow' }), row(26, { can_view: 'allow' })],
                tagged: [],
                untagged: ['finance', 'q1'],
            },
            {
                // List exists only on folders: a file is compared on View, Edit and Delete.
                case: 'a file inside matches the folder on View, Edit and Delete, the folder alone having List',
                rows: [row(20, { can_list: 'allow', can_view: 'allow' }), row(22, { can_view: 'allow' })],
                tagged: [],
                untagged: ['finance'],
            },
            {
                case: "the only differing row inside is one the reader can't see",
                rows: [row(20), HIDDEN_ROW],
                pathsDecidedByHiddenRows: ['finance/q1/'],
                tagged: [],
                untagged: ['finance'],
            },
        ])('tags a folder "Items inside differ" only when $case', (scenario) => {
            const { host } = render(scenario.rows, {
                states,
                pathsDecidedByHiddenRows: scenario.pathsDecidedByHiddenRows ?? [],
            });

            for (const name of scenario.tagged) expect(text(rowOf(host, name))).toContain('Items inside differ');
            for (const name of scenario.untagged) expect(text(rowOf(host, name))).not.toContain('Items inside differ');
        });
    });

    it('tags a folder "Items inside differ" when a row inside denies what the folder leaves unset', () => {
        const { host } = render([row(20, { can_view: 'allow' }), row(26, { can_view: 'allow', can_delete: 'deny' })]);

        expect(text(rowOf(host, 'finance'))).toContain('Items inside differ');
    });

    describe('inherited access', () => {
        it("shows a folder without a row its nearest folder row's ticks; a row's own unset stays its own", () => {
            const { host } = render([
                row(20, { can_list: 'allow', can_view: 'allow' }),
                // Closes finance/archive/ inside the open finance/.
                row(23),
                row(26),
                row(25, { can_view: 'allow' }),
            ]);

            // finance/q1/ has no row: finance/ decides it.
            expect(shownState(host, 'q1', 'View')).toBe('allow');
            expect(text(rowOf(host, 'q1'))).toContain('Inherited from finance');
            expect(text(rowOf(host, 'q1'))).not.toContain('Inherited from finance/archive');
            // finance/archive/2020/ has no row: the nearer finance/archive/ decides it, not finance/.
            expect(shownState(host, '2020', 'View')).toBe('unset');
            expect(text(rowOf(host, '2020'))).toContain('Inherited from finance/archive');
            // finance/q1/summary.csv has its own row: its unset closes it, nothing is inherited.
            expect(shownState(host, 'summary.csv', 'View')).toBe('unset');
            expect(text(rowOf(host, 'summary.csv'))).not.toContain('Inherited from');
        });

        it('shows the inherited note on the same line as the folder name', () => {
            const { host } = render([row(20, { can_view: 'allow' }), row(26)]);

            expect(text(rowOf(host, 'q1').querySelector('.file-row__resource'))).toContain('Inherited from finance');
        });

        it("names no folder when the nearest row deciding a folder is one the reader can't see", () => {
            const { host } = render([row(20, { can_view: 'allow' }), HIDDEN_ROW, row(26)], {
                pathsDecidedByHiddenRows: ['finance/q1/'],
            });

            expect(text(rowOf(host, 'q1'))).toContain("Inherited from a folder you can't see");
            expect(text(rowOf(host, 'q1'))).not.toContain('Inherited from finance');
        });

        it.each([
            {
                case: 'a copy of its folder row, with what the reader does not hold',
                // The reader holds only View on finance/budget.csv.
                storageFile: 22,
                name: 'budget.csv',
                copied: { can_view: 'allow', can_edit: 'allow', can_delete: 'deny' },
            },
            {
                case: 'a copy of the nearest folder row, closed',
                storageFile: 25,
                name: 'old.csv',
                copied: { can_view: 'unset', can_edit: 'unset', can_delete: 'unset' },
            },
        ])('starts a row added inside a folder as $case, with no copy note', ({ storageFile, name, copied }) => {
            const { fixture, host, emitted } = render([
                row(20, { can_list: 'allow', can_view: 'allow', can_edit: 'allow', can_delete: 'deny' }),
                row(23),
            ]);

            pickerOf(fixture).selectionChangeDetailed.emit({
                fileIds: [storageFile],
                folderIds: ['finance', 'finance/archive'],
            });

            const added = emitted[0].find((item) => item.storage_file === storageFile);
            expect(added).toMatchObject(copied);
            expect(text(rowOf(host, name))).not.toContain('Copied from');
        });
    });

    describe('a row of a file the reader cannot see', () => {
        it('is shown by its name with a lock, and can be neither changed nor removed', () => {
            const { host } = render([row(12), HIDDEN_ROW]);

            expect(host.querySelector('.file-row--hidden .file-row__name')?.textContent?.trim()).toBe('salaries.xlsx');
            expect(
                host.querySelector(`.file-row--hidden [aria-label="You don't have access to this file"]`)
            ).not.toBeNull();
            expect(cell(host, 'salaries.xlsx', 'View').disabled).toBe(true);
            expect(host.querySelector('[aria-label="Remove salaries.xlsx"]')).toBeNull();
            expect(host.querySelector('[aria-label="Remove report.csv"]')).not.toBeNull();
        });

        it.each([
            {
                case: 'a cell of another row changes',
                act: (host: HTMLElement) => cell(host, 'report.csv', 'View').click(),
            },
            { case: '"Clear"', act: (host: HTMLElement) => clickText(host, 'Clear') },
            { case: '"Select all"', act: (host: HTMLElement) => clickText(host, 'Select all') },
            {
                case: 'a column is toggled',
                act: (host: HTMLElement) => click(host, '[aria-label^="Delete for all files"]'),
            },
            {
                case: 'another row is removed',
                act: (host: HTMLElement) => click(host, '[aria-label="Remove report.csv"]'),
            },
        ])('is sent back unchanged when $case', ({ act }) => {
            const { host, emitted } = render([row(12), HIDDEN_ROW]);

            act(host);

            expect(emitted[0]).toContainEqual(HIDDEN_ROW);
        });

        it('is sent back unchanged when the picked files change', () => {
            const { fixture, emitted } = render([row(12), HIDDEN_ROW]);

            pickerOf(fixture).selectionChangeDetailed.emit({ fileIds: [], folderIds: [] });

            expect(emitted[0]).toEqual([HIDDEN_ROW]);
        });
    });

    it('shows the backend refusal above the list', () => {
        const { host } = render([row(10)], { refusal: 'Too many single files — grant their folder instead' });

        expect(host.querySelector('app-error-banner')?.textContent?.trim()).toBe(
            'Too many single files — grant their folder instead'
        );
    });

    describe('unpicking a row in the picker, with a reset question (the agent page)', () => {
        const FINANCE_VIEW = row(20, { can_list: 'allow', can_view: 'allow' });

        it('drops a row whose removal opens what its folder allows only after the reader confirms', async () => {
            // budget.csv is closed by its own row inside finance/, which allows View: dropping the row gives View.
            const { fixture, emitted } = render([FINANCE_VIEW, row(22)], { resetQuestion: RESET_QUESTION });
            const unpickBudget = (): void =>
                pickerOf(fixture).selectionChangeDetailed.emit({ fileIds: [], folderIds: ['finance'] });

            unpickBudget();
            await settle(fixture);

            expect(text(confirmationDialog())).toContain('budget.csv');
            // The agent page autosaves: nothing is sent while the question is open, nor after Cancel.
            expect(emitted).toEqual([]);

            answerConfirmation('cancel');
            await settle(fixture);
            expect(emitted).toEqual([]);

            unpickBudget();
            await settle(fixture);
            answerConfirmation('confirm');
            await settle(fixture);

            expect(emitted).toEqual([[FINANCE_VIEW]]);
        });

        it('drops a row whose removal changes nothing at once', () => {
            const { fixture, emitted } = render([FINANCE_VIEW, row(22, { can_view: 'allow' })], {
                resetQuestion: RESET_QUESTION,
            });

            pickerOf(fixture).selectionChangeDetailed.emit({ fileIds: [], folderIds: ['finance'] });

            expect(confirmationDialog()).toBeNull();
            expect(emitted).toEqual([[FINANCE_VIEW]]);
        });
    });

    describe('✕ on a row no folder row decides afterwards', () => {
        it('drops allows the reader could not give back only after they confirm, naming those actions', async () => {
            // The reader holds View on notes.txt, not Edit or Delete.
            const notes = row(13, { can_view: 'allow', can_edit: 'allow', can_delete: 'allow' });
            const { fixture, host, emitted } = render([notes, row(12)], { states: 'allow-only' });

            click(host, 'button[aria-label="Remove notes.txt"]');
            await settle(fixture);

            const dialog = confirmationDialog();
            expect(text(dialog)).toContain('Remove Edit and Delete on notes.txt?');
            expect(text(dialog)).toContain(
                "You don't hold Edit and Delete there, so you won't be able to give it back."
            );
            expect(emitted).toEqual([]);

            answerConfirmation('confirm');
            await settle(fixture);

            expect(emitted).toEqual([[row(12)]]);
        });

        it('removes a row at once when the reader holds every action it allows', () => {
            const { host, emitted } = render([row(12, { can_view: 'allow', can_edit: 'allow', can_delete: 'allow' })], {
                states: 'allow-only',
            });

            click(host, 'button[aria-label="Remove report.csv"]');

            expect(confirmationDialog()).toBeNull();
            expect(emitted).toEqual([[]]);
        });
    });

    describe('in two-state mode', () => {
        it('toggles a cell between allow and unset', () => {
            const { host, emitted } = render([row(12)], { states: 'allow-only' });

            for (let click = 0; click < 3; click++) cell(host, 'report.csv', 'Edit').click();

            expect(emitted.map((rows) => rows[0].can_edit)).toEqual(['allow', 'unset', 'allow']);
        });

        it('never denies, whatever the reader clicks', () => {
            const { host, emitted } = render([row(12), row(13)], { states: 'allow-only' });
            const shownStates: string[] = [];
            const readShownStates = (): void => {
                for (const button of Array.from(host.querySelectorAll('button[aria-label]'))) {
                    const state = /: (allow|deny|unset)\b/.exec(button.getAttribute('aria-label') ?? '');
                    if (state) shownStates.push(state[1]);
                }
            };

            const acts = [
                () => click(host, '[aria-label^="Edit for all files"]'),
                () => click(host, '[aria-label^="Edit for all files"]'),
                () => click(host, '[aria-label^="Delete for all files"]'),
                () => click(host, '[aria-label^="Delete for all files"]'),
                // The reader may not allow Edit on notes.txt.
                () => cell(host, 'notes.txt', 'Edit').click(),
                () => clickText(host, 'Select all'),
                () => clickText(host, 'Clear'),
            ];
            for (const act of acts) {
                act();
                readShownStates();
            }

            const sentStates = emitted
                .flat()
                .flatMap((item) => [item.can_list, item.can_view, item.can_edit, item.can_delete]);
            expect(sentStates).toContain('allow');
            expect(sentStates).not.toContain('deny');
            expect(shownStates).toContain('allow');
            expect(shownStates).not.toContain('deny');
        });
    });
});
