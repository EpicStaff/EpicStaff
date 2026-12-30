import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { FlowFilesDialogService } from '../../../../services/flow-files-dialog.service';
import { SurfaceFileRequestNoteEntry, SurfaceFileRequestsNoteComponent } from './surface-file-requests-note.component';

const FLOW_ID = 7;
const NODE_ID = 'agent-node-a';
const OTHER_NODE_ID = 'agent-node-b';
const OPEN_KEY = `flow-file-note-open:${FLOW_ID}:${NODE_ID}`;

/** The surfaces Finance and Payroll ask List, View and Edit on `finance/`; the flow gives only View. */
const GIVEN_LESS: SurfaceFileRequestNoteEntry = {
    path: 'finance/',
    surfaceNames: ['Finance', 'Payroll'],
    requestedActions: ['list', 'read', 'update'],
    givenActions: ['read'],
};
/** The surface Finance asks View on `notes.txt`; the flow gives nothing of it. */
const GIVEN_NOTHING: SurfaceFileRequestNoteEntry = {
    path: 'notes.txt',
    surfaceNames: ['Finance'],
    requestedActions: ['read'],
    givenActions: [],
};
/** The surface Team asks every permission on `storage/`; the flow gives List and View there. */
const STORAGE_GIVEN_LESS: SurfaceFileRequestNoteEntry = {
    path: 'storage/',
    surfaceNames: ['Team'],
    requestedActions: ['list', 'read', 'update', 'delete'],
    givenActions: ['list', 'read'],
};
/** A file inside `storage/` that a flow row closes: asked through the folder, given nothing. */
const CLOSED_INSIDE: SurfaceFileRequestNoteEntry = {
    path: 'storage/teams/developer/story2_plan.md',
    surfaceNames: ['Team'],
    requestedActions: ['read', 'update', 'delete'],
    givenActions: [],
};
/** The surface Finance asks List and View on `reports/`; the flow gives nothing of it. */
const FOLDER_GIVEN_NOTHING: SurfaceFileRequestNoteEntry = {
    path: 'reports/',
    surfaceNames: ['Finance'],
    requestedActions: ['list', 'read'],
    givenActions: [],
};
/** Given all that is asked. */
const GIVEN_ALL: SurfaceFileRequestNoteEntry = {
    path: 'shared/',
    surfaceNames: ['Finance'],
    requestedActions: ['read'],
    givenActions: ['read'],
};

describe('SurfaceFileRequestsNoteComponent', () => {
    const openFlowFiles = vi.fn();

    beforeEach(() => {
        localStorage.clear();
        openFlowFiles.mockClear();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FlowFilesDialogService, useValue: { open: openFlowFiles } },
            ],
        });
    });

    afterEach(() => localStorage.clear());

    function render(
        surfaceFileRequests: SurfaceFileRequestNoteEntry[],
        options: { nodeId?: string; pathsAffectedByHidden?: string[] } = {}
    ): ComponentFixture<SurfaceFileRequestsNoteComponent> {
        const fixture = TestBed.createComponent(SurfaceFileRequestsNoteComponent);
        fixture.componentRef.setInput('flowId', FLOW_ID);
        fixture.componentRef.setInput('nodeId', options.nodeId ?? NODE_ID);
        fixture.componentRef.setInput('surfaceFileRequests', surfaceFileRequests);
        fixture.componentRef.setInput('pathsAffectedByHidden', options.pathsAffectedByHidden ?? []);
        fixture.detectChanges();
        return fixture;
    }

    const text = (element: Element): string => (element.textContent ?? '').replace(/\s+/g, ' ').trim();
    const root = (fixture: ComponentFixture<unknown>): HTMLElement => fixture.nativeElement as HTMLElement;
    const toggle = (fixture: ComponentFixture<unknown>): HTMLElement =>
        root(fixture).querySelector<HTMLElement>('[aria-expanded]')!;
    const rows = (fixture: ComponentFixture<unknown>): HTMLTableRowElement[] =>
        Array.from(root(fixture).querySelectorAll<HTMLTableRowElement>('table tbody tr'));
    /**
     * The Asks-for cell of a row as its four permission slots, List, View, Edit and Delete: null for an empty slot,
     * else the icon's label and whether it is shown dimmed as given.
     */
    const slots = (row: HTMLTableRowElement): ({ label: string | null; given: boolean } | null)[] =>
        Array.from(row.querySelectorAll<HTMLElement>('.permission-slot')).map((slot) => {
            const icon = slot.querySelector('[role="img"]');
            if (!icon) return null;
            return { label: icon.getAttribute('aria-label'), given: slot.classList.contains('permission-slot--given') };
        });
    const isOpen = (fixture: ComponentFixture<unknown>): boolean =>
        toggle(fixture).getAttribute('aria-expanded') === 'true' && rows(fixture).length > 0;

    function clickToggle(fixture: ComponentFixture<unknown>): void {
        toggle(fixture).click();
        fixture.detectChanges();
    }

    // A folder's path ends with "/"; a zero part is left out.
    it.each([
        {
            count: 'three folders and one file closed inside one of them',
            entries: [GIVEN_LESS, STORAGE_GIVEN_LESS, FOLDER_GIVEN_NOTHING, CLOSED_INSIDE, GIVEN_ALL],
            header: '3 folders and 1 file: the agent gets less than its surfaces ask',
        },
        {
            count: 'one folder',
            entries: [GIVEN_LESS, GIVEN_ALL],
            header: '1 folder: the agent gets less than its surfaces ask',
        },
        {
            count: 'two files',
            entries: [GIVEN_NOTHING, CLOSED_INSIDE, GIVEN_ALL],
            header: '2 files: the agent gets less than its surfaces ask',
        },
    ])('counts the folders and files given nothing or less in the header by type: $count', ({ entries, header }) => {
        const fixture = render(entries);

        expect(text(toggle(fixture))).toBe(header);
    });

    it('starts collapsed, showing only the header line, whose link opens the flow files', () => {
        const fixture = render([GIVEN_NOTHING]);

        expect(toggle(fixture).getAttribute('aria-expanded')).toBe('false');
        expect(rows(fixture)).toHaveLength(0);
        expect(text(root(fixture))).not.toContain('notes.txt');
        const link = Array.from(root(fixture).querySelectorAll<HTMLElement>('a, button')).find(
            (element) => text(element) === 'Open flow files'
        );
        link!.click();
        expect(openFlowFiles).toHaveBeenCalledTimes(1);
    });

    it('remembers the open note per node: another node starts collapsed, the opened one is open again', () => {
        const fixture = render([GIVEN_NOTHING]);
        clickToggle(fixture);
        expect(isOpen(fixture)).toBe(true);

        fixture.componentRef.setInput('nodeId', OTHER_NODE_ID);
        fixture.detectChanges();
        expect(isOpen(fixture)).toBe(false);

        fixture.componentRef.setInput('nodeId', NODE_ID);
        fixture.detectChanges();
        expect(isOpen(fixture)).toBe(true);
    });

    it('keeps the open state in the browser until the user closes the note', () => {
        const opened = render([GIVEN_NOTHING]);
        clickToggle(opened);
        expect(localStorage.getItem(OPEN_KEY)).toBe('1');
        opened.destroy();

        const reloaded = render([GIVEN_NOTHING]);
        expect(isOpen(reloaded)).toBe(true);
        expect(isOpen(render([GIVEN_NOTHING], { nodeId: OTHER_NODE_ID }))).toBe(false);

        clickToggle(reloaded);
        expect(localStorage.getItem(OPEN_KEY)).not.toBe('1');
        reloaded.destroy();
        expect(isOpen(render([GIVEN_NOTHING]))).toBe(false);
    });

    it('opened, lists every folder and file given nothing or less, a closed item inside included, with four permission slots', () => {
        const fixture = render([STORAGE_GIVEN_LESS, CLOSED_INSIDE, GIVEN_NOTHING, GIVEN_LESS, GIVEN_ALL]);
        clickToggle(fixture);

        const headers = Array.from(root(fixture).querySelectorAll('table thead th')).map(text);
        expect(headers).toEqual(['Resource', 'Asked by', 'Asks for']);
        const cells = rows(fixture).map((row) => Array.from(row.querySelectorAll('td')));
        expect(cells.map((rowCells) => text(rowCells[0]))).toEqual([
            'storage/',
            'storage/teams/developer/story2_plan.md',
            'notes.txt',
            'finance/',
        ]);
        expect(text(cells[3][1])).toContain('Finance');
        expect(text(cells[3][1])).toContain('Payroll');
        const missing = (label: string) => ({ label: `${label} — the flow does not give it`, given: false });
        const given = (label: string) => ({ label: `${label} — the flow gives it`, given: true });
        expect(rows(fixture).map(slots)).toEqual([
            [given('List'), given('View'), missing('Edit'), missing('Delete')],
            [null, missing('View'), missing('Edit'), missing('Delete')],
            [null, missing('View'), null, null],
            [missing('List'), given('View'), missing('Edit'), null],
        ]);
    });

    it('opened, tells inside its row that access the reader cannot see affects a listed path', () => {
        const fixture = render([GIVEN_LESS, GIVEN_NOTHING], { pathsAffectedByHidden: ['notes.txt'] });
        clickToggle(fixture);

        const [financeRow, notesRow] = rows(fixture);
        expect(text(notesRow)).toContain("Affected by access you can't see");
        expect(text(financeRow)).not.toContain("Affected by access you can't see");
        expect(text(root(fixture))).not.toContain('"notes.txt":');
    });

    it('opened, tells of a path given all but affected by hidden access in a quiet line, not a row', () => {
        const fixture = render([GIVEN_NOTHING, GIVEN_ALL], { pathsAffectedByHidden: ['shared/'] });
        clickToggle(fixture);

        expect(rows(fixture).map((row) => text(row))).not.toContainEqual(expect.stringContaining('shared/'));
        expect(text(root(fixture))).toContain(`"shared/": Affected by access you can't see`);
    });

    it('renders nothing when the flow gives all that is asked', () => {
        const fixture = render([GIVEN_ALL]);

        expect(root(fixture).children.length).toBe(0);
        expect(text(root(fixture))).toBe('');
    });
});
