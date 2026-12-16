import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ActionCode, CatalogResponse, FileAccessAction } from '@shared/models';
import { Observable, of, throwError } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { SelectDropdownComponent } from '../select-dropdown/select-dropdown.component';
import {
    MachineFileAccessListComponent,
    MachineFileAccessRow,
    MachineFileTreeNode,
} from './machine-file-access-list.component';

const { Read, Update, Delete } = ActionCode;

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

let catalogRequest: () => Observable<CatalogResponse>;

beforeEach(() => {
    catalogRequest = () => of(CATALOG);
    TestBed.configureTestingModule({
        providers: [{ provide: PermissionsService, useValue: { loadCatalog: () => catalogRequest() } }],
    });
});

/** `report.csv` (View, Edit, Delete), `hr/` (View and Edit, no Create) and `notes.txt` (View only), all visible. */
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
        frozenCellReason: (row: MachineFileAccessRow, action: FileAccessAction) => string | null;
        readonly: boolean;
        refusal: string;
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

function cell(host: HTMLElement, name: string, column: string): HTMLButtonElement {
    const found = Array.from(host.querySelectorAll<HTMLButtonElement>('.perm-cell')).find((button) =>
        button.getAttribute('aria-label')?.startsWith(`${name}, ${column}:`)
    );
    if (!found) throw new Error(`no ${column} cell for ${name}`);
    return found;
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

// jsdom has no ResizeObserver; the picker's overflow tooltip needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

describe('MachineFileAccessListComponent', () => {
    it('cycles a cell the reader may allow through allow, deny and unset', () => {
        const { host, emitted } = render([row(12)]);

        for (let click = 0; click < 3; click++) cell(host, 'report.csv', 'Edit').click();

        expect(emitted.map((rows) => rows[0].can_edit)).toEqual(['allow', 'deny', 'unset']);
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
    ])('never allows $case and names what is missing; deny stays available', ({ name, column, missing }) => {
        const { host, emitted } = render([row(13), row(10)]);
        const greyed = cell(host, name, column);
        expect(greyed.classList).toContain('perm-cell--greyed');
        expect(greyed.getAttribute('aria-label')).toBe(`${name}, ${column}: unset. Allowing it needs your ${missing}`);

        greyed.click();
        cell(host, name, column).click();

        const field = column === 'Edit' ? 'can_edit' : 'can_delete';
        const index = name === 'hr' ? 1 : 0;
        expect(emitted.map((rows) => rows[index][field])).toEqual(['deny', 'unset']);
    });

    it('names what is missing by its action code when the permissions catalog is unavailable', () => {
        catalogRequest = () => throwError(() => new Error('catalog failed'));
        const { host } = render([row(13)]);

        expect(cell(host, 'notes.txt', 'Edit').getAttribute('aria-label')).toBe(
            'notes.txt, Edit: unset. Allowing it needs your update on this file'
        );
    });

    it('turns an allow the reader could not give into deny, never back into allow', () => {
        const { host, emitted } = render([row(13, { can_edit: 'allow' })]);

        for (let click = 0; click < 3; click++) cell(host, 'notes.txt', 'Edit').click();

        expect(emitted.map((rows) => rows[0].can_edit)).toEqual(['deny', 'unset', 'deny']);
    });

    it('"Select all" allows only what the reader may allow', () => {
        const { host, emitted } = render([row(13), row(12)]);

        clickText(host, 'Select all');

        expect(emitted[0]).toEqual([
            row(13, { can_list: 'allow', can_view: 'allow' }),
            row(12, { can_list: 'allow', can_view: 'allow', can_edit: 'allow', can_delete: 'allow' }),
        ]);
    });

    it('denies a column on every row with the second header click when only some rows may allow it', () => {
        const { host, emitted } = render([row(12), row(13)]);

        click(host, '[aria-label^="Edit for all files"]');
        click(host, '[aria-label^="Edit for all files"]');

        expect(emitted.map((rows) => rows.map((item) => item.can_edit))).toEqual([
            ['allow', 'unset'],
            ['deny', 'deny'],
        ]);
    });

    it('cycles a column no row may allow through deny and unset', () => {
        const { host, emitted } = render([row(13)]);

        click(host, '[aria-label^="Edit for all files"]');
        click(host, '[aria-label^="Edit for all files"]');

        expect(emitted.map((rows) => rows[0].can_edit)).toEqual(['deny', 'unset']);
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
            const picker = fixture.debugElement.query(By.directive(SelectDropdownComponent))
                .componentInstance as SelectDropdownComponent;

            picker.selectionChangeDetailed.emit({ fileIds: [], folderIds: [] });

            expect(emitted[0]).toEqual([HIDDEN_ROW]);
        });
    });

    it('shows the backend refusal above the list', () => {
        const { host } = render([row(10)], { refusal: 'Too many single files — grant their folder instead' });

        expect(host.querySelector('app-error-banner')?.textContent?.trim()).toBe(
            'Too many single files — grant their folder instead'
        );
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

    describe('a frozen cell', () => {
        const FROZEN_REASON = 'Changing View needs your View on report.csv';
        const frozenCellReason = (item: MachineFileAccessRow, action: FileAccessAction): string | null =>
            item.storage_file === 12 && action === 'view' ? FROZEN_REASON : null;

        it('is disabled and gives its reason on hover', () => {
            const { fixture, host } = render([row(12)], { frozenCellReason, states: 'allow-only' });
            const frozen = cell(host, 'report.csv', 'View');

            // A disabled button gets no mouse events: the reason must sit on an element around it.
            const hoverTexts = fixture.debugElement
                .queryAll(By.directive(MatTooltip))
                .filter((element) => element.nativeElement !== frozen && element.nativeElement.contains(frozen))
                .map((element) => element.injector.get(MatTooltip).message);

            expect(frozen.disabled).toBe(true);
            expect(hoverTexts).toContain(FROZEN_REASON);
            expect(cell(host, 'report.csv', 'Edit').disabled).toBe(false);
        });

        it.each([
            {
                case: 'it is clicked',
                frozenState: 'allow' as const,
                otherBefore: 'unset' as const,
                otherAfter: 'unset' as const,
                act: (host: HTMLElement) => cell(host, 'report.csv', 'View').click(),
            },
            {
                case: 'its column is toggled',
                frozenState: 'unset' as const,
                otherBefore: 'unset' as const,
                otherAfter: 'allow' as const,
                act: (host: HTMLElement) => click(host, '[aria-label^="View for all files"]'),
            },
            {
                case: '"Select all" is clicked',
                frozenState: 'unset' as const,
                otherBefore: 'unset' as const,
                otherAfter: 'allow' as const,
                act: (host: HTMLElement) => clickText(host, 'Select all'),
            },
            {
                case: '"Clear" is clicked',
                frozenState: 'allow' as const,
                otherBefore: 'allow' as const,
                otherAfter: 'unset' as const,
                act: (host: HTMLElement) => clickText(host, 'Clear'),
            },
        ])('keeps its state when $case', ({ frozenState, otherBefore, otherAfter, act }) => {
            const rows = [row(12, { can_view: frozenState }), row(13, { can_view: otherBefore })];
            const { host, emitted } = render(rows, { frozenCellReason, states: 'allow-only' });

            act(host);

            const latest = emitted.at(-1) ?? rows;
            expect(latest.map((item) => item.can_view)).toEqual([frozenState, otherAfter]);
        });

        it('keeps its row from being removed', () => {
            const { host, emitted } = render([row(12, { can_view: 'allow' }), row(13)], {
                frozenCellReason,
                states: 'allow-only',
            });
            expect(host.querySelector('[aria-label="Remove notes.txt"]')).not.toBeNull();

            host.querySelector<HTMLButtonElement>('[aria-label="Remove report.csv"]')?.click();

            expect(emitted.every((rows) => rows.some((item) => item.storage_file === 12))).toBe(true);
        });
    });
});
