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
    const isOpen = (fixture: ComponentFixture<unknown>): boolean =>
        toggle(fixture).getAttribute('aria-expanded') === 'true' && rows(fixture).length > 0;

    function clickToggle(fixture: ComponentFixture<unknown>): void {
        toggle(fixture).click();
        fixture.detectChanges();
    }

    it.each([
        {
            count: 'two files, one given nothing and one given less',
            entries: [GIVEN_LESS, GIVEN_NOTHING, GIVEN_ALL],
            header: '2 files: the agent gets less than its surfaces ask',
        },
        {
            count: 'one file',
            entries: [GIVEN_NOTHING, GIVEN_ALL],
            header: '1 file: the agent gets less than its surfaces ask',
        },
    ])('counts the files given nothing or less in the header: $count', ({ entries, header }) => {
        const fixture = render(entries);

        expect(text(root(fixture))).toContain(header);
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

    it('opened, shows a row per file given nothing or less with its askers and an icon per asked permission', () => {
        const fixture = render([GIVEN_LESS, GIVEN_NOTHING, GIVEN_ALL]);
        clickToggle(fixture);

        const cells = rows(fixture).map((row) => Array.from(row.querySelectorAll('td')));
        expect(cells.map((rowCells) => text(rowCells[0]))).toEqual(['finance/', 'notes.txt']);
        expect(text(cells[0][1])).toContain('Finance');
        expect(text(cells[0][1])).toContain('Payroll');
        const iconLabels = cells.map((rowCells) =>
            Array.from(rowCells[2].querySelectorAll('[role="img"]')).map((icon) => icon.getAttribute('aria-label'))
        );
        expect(iconLabels).toEqual([
            ['List — the flow does not give it', 'View — the flow gives it', 'Edit — the flow does not give it'],
            ['View — the flow does not give it'],
        ]);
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
