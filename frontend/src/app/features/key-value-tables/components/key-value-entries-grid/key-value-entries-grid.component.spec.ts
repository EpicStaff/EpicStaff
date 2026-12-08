import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { NEVER, Observable, of, Subject, throwError } from 'rxjs';

import { KeyValueTable, KeyValueTableEntry, KeyValueTableEntryListItem } from '../../models/key-value-table.model';
import { KeyValueTablesApiService } from '../../services/key-value-tables-api.service';
import { FAKE_MONACO, useFakeJsonEditor } from '../../testing/fake-json-editor.component';
import { KeyValueEntriesGridComponent } from './key-value-entries-grid.component';

// AG Grid in jsdom is slow to start on a loaded machine.
vi.setConfig({ testTimeout: 20000 });

const TABLE: KeyValueTable = {
    id: 1,
    name: 'profiles',
    description: '',
    entry_count: 0,
    created_at: '2026-09-24T00:00:00Z',
    updated_at: '2026-09-24T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

const RUN_ENTRY: KeyValueTableEntryListItem = {
    id: 11,
    table: 1,
    key: 'profile_42',
    value_preview: '{"plan": "pro"}',
    value_truncated: false,
    created_at: '2026-09-27T12:00:00Z',
    // Midday UTC, so the calendar day is the same in every test-runner timezone.
    updated_at: '2026-09-27T12:00:00Z',
    updated_by_session: 123,
    updated_by_graph: 5,
    updated_by_graph_name: 'Customer onboarding',
};
const RUN_ENTRY_FULL: KeyValueTableEntry = {
    id: 11,
    table: 1,
    key: 'profile_42',
    value: { plan: 'pro' },
    created_at: RUN_ENTRY.created_at,
    updated_at: RUN_ENTRY.updated_at,
    updated_by_session: 123,
    updated_by_graph: 5,
    updated_by_graph_name: 'Customer onboarding',
};
const HAND_EDITED_ENTRY: KeyValueTableEntryListItem = {
    ...RUN_ENTRY,
    id: 12,
    key: 'manual',
    updated_by_session: null,
    updated_by_graph: null,
    updated_by_graph_name: null,
};

// jsdom has no ResizeObserver; app-button's overflow directive and AG Grid only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

// jsdom has no layout: offsetParent is null, every rect is zero and nothing counts as visible. AG Grid positions
// the value editor popup against the offset parent, and closes it once its cell looks gone (a zero rect).
function stubLayout(): () => void {
    const offsetParent = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetParent');
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', {
        configurable: true,
        get(this: HTMLElement) {
            return this.parentElement;
        },
    });
    const checkVisibility =
        'checkVisibility' in Element.prototype
            ? vi.spyOn(Element.prototype, 'checkVisibility').mockReturnValue(true)
            : null;
    const rect = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 100, 40));
    return () => {
        if (offsetParent) Object.defineProperty(HTMLElement.prototype, 'offsetParent', offsetParent);
        checkVisibility?.mockRestore();
        rect.mockRestore();
    };
}

interface EntriesQuery {
    table: number;
    search: string;
    ordering: string;
    offset: number;
}
type EntriesPage = { count: number; next: null; previous: null; results: KeyValueTableEntryListItem[] };

interface RenderOptions {
    canCreate?: boolean;
    canUpdate?: boolean;
    canDelete?: boolean;
    entries?: KeyValueTableEntryListItem[];
    getEntries?: (query: EntriesQuery) => Observable<EntriesPage>;
    getEntry?: (id: number) => Observable<KeyValueTableEntry>;
    createEntry?: (body: unknown) => Observable<KeyValueTableEntry>;
    updateEntry?: (id: number, body: unknown) => Observable<KeyValueTableEntry>;
}

function renderGrid(options: RenderOptions = {}) {
    const getEntries = vi.fn(
        options.getEntries ??
            ((query: EntriesQuery) => {
                const results = query.table === 1 ? (options.entries ?? [RUN_ENTRY, HAND_EDITED_ENTRY]) : [];
                return of({ count: results.length, next: null, previous: null, results });
            })
    );
    const api = {
        getEntries,
        getEntry: vi.fn(options.getEntry ?? (() => of(RUN_ENTRY_FULL))),
        createEntry: vi.fn(options.createEntry ?? (() => NEVER)),
        updateEntry: vi.fn(options.updateEntry ?? (() => NEVER)),
        deleteEntry: vi.fn(() => of(undefined)),
    };
    const confirmDelete = vi.fn(() => of(true));
    // jsdom cannot load Monaco: the value editor gets a stand-in that binds keys the way Monaco does.
    vi.stubGlobal('monaco', FAKE_MONACO);
    useFakeJsonEditor();
    TestBed.configureTestingModule({
        providers: [
            provideRouter([]),
            { provide: KeyValueTablesApiService, useValue: api },
            { provide: ConfirmationDialogService, useValue: { confirmDelete } },
        ],
    });
    const fixture = TestBed.createComponent(KeyValueEntriesGridComponent);
    fixture.componentRef.setInput('table', TABLE);
    fixture.componentRef.setInput('canCreate', options.canCreate ?? false);
    fixture.componentRef.setInput('canUpdate', options.canUpdate ?? false);
    fixture.componentRef.setInput('canDelete', options.canDelete ?? false);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    return { fixture, element, api, confirmDelete };
}

// AG Grid renders, starts and stops editing across a few macrotasks.
async function settle(fixture: { detectChanges: () => void }): Promise<void> {
    for (let round = 0; round < 4; round++) {
        fixture.detectChanges();
        await new Promise((resolve) => setTimeout(resolve));
    }
    fixture.detectChanges();
}

function cell(element: HTMLElement, rowId: string, colId: string): HTMLElement | null {
    return element.querySelector<HTMLElement>(`.ag-row[row-id="${rowId}"] [col-id="${colId}"]`);
}

// Clicks a page number in the pagination controls under the grid.
async function goToPage(fixture: { detectChanges: () => void }, element: HTMLElement, page: number): Promise<void> {
    element.querySelector<HTMLButtonElement>(`app-pagination-controls button[aria-label="Page ${page}"]`)?.click();
    await settle(fixture);
}

function keydown(target: Element | null | undefined, key: string, init: KeyboardEventInit = {}): void {
    target?.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init }));
}

function type(field: HTMLInputElement | HTMLTextAreaElement | null, text: string): void {
    if (!field) return;
    field.value = text;
    field.dispatchEvent(new Event('input', { bubbles: true }));
}

// A real double-click focuses the cell on its first press; jsdom does not, so focus it first.
async function openEditor(fixture: { detectChanges: () => void }, target: HTMLElement | null): Promise<void> {
    target?.focus();
    target?.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, detail: 2 }));
    await settle(fixture);
}

// The key editor sits in its cell, or in a popup over it while it shows an error.
function keyEditor(): HTMLInputElement | null {
    return document.querySelector<HTMLInputElement>('app-entry-cell-editor input');
}

function editorError(field: HTMLElement | null): string | undefined {
    const describedBy = field?.getAttribute('aria-describedby');
    return describedBy ? document.getElementById(describedBy)?.textContent?.trim() : undefined;
}

// The value editor is a popup, which AG Grid may attach outside the cell.
function valueEditor(): HTMLTextAreaElement | null {
    return document.querySelector<HTMLTextAreaElement>('app-entry-cell-editor app-json-editor textarea');
}

function envelopeBadRequest(attr: string, detail: string): HttpErrorResponse {
    return new HttpErrorResponse({
        status: 400,
        error: { type: 'validation_error', errors: [{ code: 'unique', detail, attr }] },
    });
}

describe('KeyValueEntriesGridComponent in-place editing', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('offers no editing, adding or deleting without the permissions', async () => {
        const { fixture, element } = renderGrid();
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'key'));

        expect(keyEditor()).toBeNull();
        expect(element.querySelector('.entries-grid__header app-button')).toBeNull();
        expect(element.querySelector('[col-id="actions"]')).toBeNull();
    });

    it('renames a key on Enter', async () => {
        const saved = { ...RUN_ENTRY_FULL, key: 'profile_43' };
        const { fixture, element, api } = renderGrid({ canUpdate: true, updateEntry: () => of(saved) });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'key'));

        type(keyEditor(), 'profile_43');
        keydown(keyEditor(), 'Enter');
        await settle(fixture);

        expect(api.updateEntry).toHaveBeenCalledWith(11, { key: 'profile_43' });
        expect(keyEditor()).toBeNull();
        // Reloaded, so the row shows the server's own key and preview.
        expect(api.getEntries).toHaveBeenCalledTimes(2);
    });

    it('cancels a key edit on Escape', async () => {
        const { fixture, element, api } = renderGrid({ canUpdate: true });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'key'));

        type(keyEditor(), 'other');
        keydown(keyEditor(), 'Escape');
        await settle(fixture);

        expect(api.updateEntry).not.toHaveBeenCalled();
        expect(keyEditor()).toBeNull();
        expect(cell(element, '11', 'key')?.textContent).toContain('profile_42');
    });

    it('loads the full value into the editor, keeps Enter for new lines and saves on Ctrl+Enter', async () => {
        onTestFinished(stubLayout());
        const saved = { ...RUN_ENTRY_FULL, value: { plan: 'team' } };
        const { fixture, element, api } = renderGrid({ canUpdate: true, updateEntry: () => of(saved) });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'value'));

        expect(api.getEntry).toHaveBeenCalledWith(11);
        expect(valueEditor()?.value).toBe('{\n  "plan": "pro"\n}');

        type(valueEditor(), '{\n  "plan": "team"\n}');
        keydown(valueEditor(), 'Enter');
        await settle(fixture);
        expect(valueEditor()).not.toBeNull();
        expect(api.updateEntry).not.toHaveBeenCalled();

        keydown(valueEditor(), 'Enter', { ctrlKey: true });
        await settle(fixture);
        expect(api.updateEntry).toHaveBeenCalledWith(11, { value: { plan: 'team' } });
        expect(valueEditor()).toBeNull();
    });

    it('saves the value on Tab, as on Ctrl+Enter', async () => {
        onTestFinished(stubLayout());
        const saved = { ...RUN_ENTRY_FULL, value: { plan: 'team' } };
        const { fixture, element, api } = renderGrid({ canUpdate: true, updateEntry: () => of(saved) });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'value'));

        type(valueEditor(), '{"plan": "team"}');
        keydown(valueEditor(), 'Tab');
        await settle(fixture);
        expect(api.updateEntry).toHaveBeenCalledWith(11, { value: { plan: 'team' } });
        expect(valueEditor()).toBeNull();
    });

    it('opens the saved value next time, without fetching it again', async () => {
        onTestFinished(stubLayout());
        const saved = { ...RUN_ENTRY_FULL, value: { plan: 'team' }, updated_at: '2026-09-28T12:00:00Z' };
        let row = RUN_ENTRY;
        const { fixture, element, api } = renderGrid({
            canUpdate: true,
            getEntries: () => of({ count: 1, next: null, previous: null, results: [row] }),
            updateEntry: () => {
                row = { ...RUN_ENTRY, value_preview: '{"plan": "team"}', updated_at: saved.updated_at };
                return of(saved);
            },
        });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'value'));
        type(valueEditor(), '{"plan": "team"}');
        keydown(valueEditor(), 'Enter', { ctrlKey: true });
        await settle(fixture);

        await openEditor(fixture, cell(element, '11', 'value'));
        expect(api.getEntry).toHaveBeenCalledOnce();
        expect(valueEditor()?.value).toBe('{\n  "plan": "team"\n}');
    });

    it('keeps invalid JSON in the editor without saving', async () => {
        onTestFinished(stubLayout());
        const { fixture, element, api } = renderGrid({ canUpdate: true });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'value'));

        type(valueEditor(), '{oops');
        keydown(valueEditor(), 'Enter', { ctrlKey: true });
        await settle(fixture);

        expect(api.updateEntry).not.toHaveBeenCalled();
        expect(valueEditor()?.value).toBe('{oops');
    });

    it('keeps invalid JSON committed by a click outside, for the next time the cell opens', async () => {
        onTestFinished(stubLayout());
        const outside = document.body.appendChild(document.createElement('button'));
        onTestFinished(() => outside.remove());
        const { fixture, element, api } = renderGrid({ canUpdate: true });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'value'));
        type(valueEditor(), '{oops');
        // A real click outside: the press closes the popup editor, then focus moves.
        outside.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
        outside.focus();
        await settle(fixture);

        expect(api.updateEntry).not.toHaveBeenCalled();
        expect(valueEditor()).toBeNull();

        // Opening another cell first does not throw the rejected edit away.
        await openEditor(fixture, cell(element, '12', 'key'));
        keydown(keyEditor(), 'Escape');
        await settle(fixture);

        await openEditor(fixture, cell(element, '11', 'value'));
        expect(valueEditor()?.value).toBe('{oops');
    });

    it('puts a rejected key rename back into the key cell with the server reason', async () => {
        onTestFinished(stubLayout());
        const { fixture, element } = renderGrid({
            canUpdate: true,
            updateEntry: () => throwError(() => envelopeBadRequest('key', 'An entry with this key already exists.')),
        });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'key'));

        type(keyEditor(), 'manual');
        keydown(keyEditor(), 'Enter');
        await settle(fixture);

        const editor = keyEditor();
        expect(editor?.value).toBe('manual');
        expect(editorError(editor)).toBe('An entry with this key already exists.');
    });

    it('does not let a row be edited again until its save has landed', async () => {
        const saved = new Subject<KeyValueTableEntry>();
        const { fixture, element, api } = renderGrid({ canUpdate: true, updateEntry: () => saved });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'key'));
        type(keyEditor(), 'profile_43');
        keydown(keyEditor(), 'Enter');
        await settle(fixture);

        await openEditor(fixture, cell(element, '11', 'key'));
        expect(keyEditor()).toBeNull();

        saved.next({ ...RUN_ENTRY_FULL, key: 'profile_43' });
        await settle(fixture);
        expect(api.getEntries).toHaveBeenCalledTimes(2);
        await openEditor(fixture, cell(element, '11', 'key'));
        expect(keyEditor()).not.toBeNull();
    });

    it('keeps a row locked until its last overlapping save and the reload after it have landed', async () => {
        onTestFinished(stubLayout());
        const keySave = new Subject<KeyValueTableEntry>();
        const valueSave = new Subject<KeyValueTableEntry>();
        let listed = RUN_ENTRY;
        let serverValue: unknown = { plan: 'pro' };
        const { fixture, element, api } = renderGrid({
            canUpdate: true,
            getEntries: () => of({ count: 1, next: null, previous: null, results: [listed] }),
            getEntry: () =>
                of({ ...RUN_ENTRY_FULL, key: listed.key, value: serverValue, updated_at: listed.updated_at }),
            updateEntry: (_id, body) => ('key' in (body as object) ? keySave : valueSave),
        });
        await settle(fixture);

        // Tab from the renamed key goes on to the value while the rename is on its way; both saves are now pending.
        await openEditor(fixture, cell(element, '11', 'key'));
        type(keyEditor(), 'profile_43');
        keydown(keyEditor(), 'Tab');
        await settle(fixture);
        type(valueEditor(), '{"plan": "team"}');
        keydown(valueEditor(), 'Enter', { ctrlKey: true });
        await settle(fixture);
        expect(api.updateEntry).toHaveBeenCalledTimes(2);

        // The rename and its reload land first: the value save is still out, so the row stays locked.
        listed = { ...RUN_ENTRY, key: 'profile_43', updated_at: '2026-09-28T12:00:00Z' };
        keySave.next({ ...RUN_ENTRY_FULL, key: 'profile_43', updated_at: listed.updated_at });
        await settle(fixture);
        expect(api.getEntries).toHaveBeenCalledTimes(2);
        await openEditor(fixture, cell(element, '11', 'value'));
        expect(valueEditor()).toBeNull();

        // The value save and its reload land: the row unlocks and shows the saved value, not the rename's copy.
        serverValue = { plan: 'team' };
        listed = { ...listed, value_preview: '{"plan": "team"}', updated_at: '2026-09-28T12:00:01Z' };
        valueSave.next({ ...RUN_ENTRY_FULL, key: 'profile_43', value: serverValue, updated_at: listed.updated_at });
        await settle(fixture);
        expect(api.getEntries).toHaveBeenCalledTimes(3);
        await openEditor(fixture, cell(element, '11', 'value'));
        expect(valueEditor()?.value).toBe('{\n  "plan": "team"\n}');
    });

    it('unlocks the row with a reload when the last overlapping save fails, keeping its text', async () => {
        onTestFinished(stubLayout());
        const keySave = new Subject<KeyValueTableEntry>();
        const valueSave = new Subject<KeyValueTableEntry>();
        let listed = RUN_ENTRY;
        const { fixture, element, api } = renderGrid({
            canUpdate: true,
            getEntries: () => of({ count: 1, next: null, previous: null, results: [listed] }),
            updateEntry: (_id, body) => ('key' in (body as object) ? keySave : valueSave),
        });
        await settle(fixture);

        await openEditor(fixture, cell(element, '11', 'key'));
        type(keyEditor(), 'profile_43');
        keydown(keyEditor(), 'Tab');
        await settle(fixture);
        type(valueEditor(), '{"plan": "team"}');
        keydown(valueEditor(), 'Enter', { ctrlKey: true });
        await settle(fixture);

        // The rename and its reload land while the value save is still out.
        listed = { ...RUN_ENTRY, key: 'profile_43', updated_at: '2026-09-28T12:00:00Z' };
        keySave.next({ ...RUN_ENTRY_FULL, key: 'profile_43', updated_at: listed.updated_at });
        await settle(fixture);
        expect(api.getEntries).toHaveBeenCalledTimes(2);

        // The value save fails: a follow-up reload brings the rename and unlocks the row.
        valueSave.error(envelopeBadRequest('value', 'Too large.'));
        await settle(fixture);
        expect(api.getEntries).toHaveBeenCalledTimes(3);

        await openEditor(fixture, cell(element, '11', 'value'));
        expect(valueEditor()?.value).toBe('{"plan": "team"}');
    });

    // The grid picks the next cell before the rename locks the row. That is safe: each commit sends only its own
    // field, so the value saved next cannot undo the rename.
    it('goes on to the value on Tab from a renamed key, and saves only the value there', async () => {
        onTestFinished(stubLayout());
        const { fixture, element, api } = renderGrid({ canUpdate: true, updateEntry: () => NEVER });
        await settle(fixture);
        await openEditor(fixture, cell(element, '11', 'key'));
        type(keyEditor(), 'profile_43');
        keydown(keyEditor(), 'Tab');
        await settle(fixture);
        expect(api.updateEntry).toHaveBeenCalledWith(11, { key: 'profile_43' });
        expect(valueEditor()?.value).toBe('{\n  "plan": "pro"\n}');

        type(valueEditor(), '{"plan": "team"}');
        keydown(valueEditor(), 'Enter', { ctrlKey: true });
        await settle(fixture);
        expect(api.updateEntry).toHaveBeenLastCalledWith(11, { value: { plan: 'team' } });
    });
});

describe('KeyValueEntriesGridComponent new entry row', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function addButton(element: HTMLElement): HTMLElement | null {
        return element.querySelector<HTMLElement>('.entries-grid__header app-button');
    }

    it('creates the entry when its key is committed, with the default null value', async () => {
        const created = { ...RUN_ENTRY_FULL, id: 99, key: 'fresh', value: null };
        const { fixture, element, api } = renderGrid({ canCreate: true, createEntry: () => of(created) });
        await settle(fixture);
        addButton(element)?.click();
        await settle(fixture);

        type(keyEditor(), 'fresh');
        keydown(keyEditor(), 'Enter');
        await settle(fixture);

        expect(api.createEntry).toHaveBeenCalledWith({ table: 1, key: 'fresh', value: null });
        expect(element.querySelector('[row-id="new-entry"]')).toBeNull();
        // Reloaded, so the new entry shows up where the server sorts it.
        expect(api.getEntries).toHaveBeenCalledTimes(2);
    });

    it('disappears when its key is committed empty, creating nothing', async () => {
        const { fixture, element, api } = renderGrid({ canCreate: true });
        await settle(fixture);
        addButton(element)?.click();
        await settle(fixture);

        type(keyEditor(), '   ');
        keydown(keyEditor(), 'Enter');
        await settle(fixture);

        expect(element.querySelector('[row-id="new-entry"]')).toBeNull();
        expect(api.createEntry).not.toHaveBeenCalled();
    });

    function rejectingGrid() {
        return renderGrid({
            canCreate: true,
            createEntry: () => throwError(() => envelopeBadRequest('key', 'An entry with this key already exists.')),
        });
    }

    it('keeps the row and reopens its key when the server rejects the key', async () => {
        onTestFinished(stubLayout());
        const { fixture, element } = rejectingGrid();
        await settle(fixture);
        addButton(element)?.click();
        await settle(fixture);
        type(keyEditor(), 'manual');
        keydown(keyEditor(), 'Enter');
        await settle(fixture);

        expect(element.querySelector('[row-id="new-entry"]')).not.toBeNull();
        expect(keyEditor()?.value).toBe('manual');
    });

    it('drops the row on Escape after a rejected create, without sending it again', async () => {
        onTestFinished(stubLayout());
        const { fixture, element, api } = rejectingGrid();
        await settle(fixture);
        addButton(element)?.click();
        await settle(fixture);
        type(keyEditor(), 'manual');
        keydown(keyEditor(), 'Enter');
        await settle(fixture);

        keydown(keyEditor(), 'Escape');
        await settle(fixture);
        expect(element.querySelector('[row-id="new-entry"]')).toBeNull();
        expect(api.createEntry).toHaveBeenCalledOnce();
    });

    it('drops the row on Escape in the value after Tab from the key, creating nothing', async () => {
        onTestFinished(stubLayout());
        const { fixture, element, api } = renderGrid({ canCreate: true });
        await settle(fixture);
        addButton(element)?.click();
        await settle(fixture);
        type(keyEditor(), 'fresh');
        keydown(keyEditor(), 'Tab');
        await settle(fixture);
        expect(valueEditor()).not.toBeNull();

        keydown(valueEditor(), 'Escape');
        await settle(fixture);
        expect(element.querySelector('[row-id="new-entry"]')).toBeNull();
        expect(api.createEntry).not.toHaveBeenCalled();
    });

    it('keeps the key of a create rejected on a click outside and retries on the next commit', async () => {
        onTestFinished(stubLayout());
        const outside = document.body.appendChild(document.createElement('button'));
        onTestFinished(() => outside.remove());
        const { fixture, element, api } = rejectingGrid();
        await settle(fixture);
        addButton(element)?.click();
        await settle(fixture);
        type(keyEditor(), 'manual');
        outside.focus();
        await settle(fixture);

        expect(api.createEntry).toHaveBeenCalledOnce();
        expect(keyEditor()).toBeNull();

        await openEditor(fixture, cell(element, 'new-entry', 'key'));
        expect(keyEditor()?.value).toBe('manual');
        keydown(keyEditor(), 'Enter');
        await settle(fixture);
        expect(api.createEntry).toHaveBeenCalledTimes(2);
    });
});

describe('KeyValueEntriesGridComponent delete', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('deletes an entry only once the deletion is confirmed, then tells the page', async () => {
        const { fixture, element, api, confirmDelete } = renderGrid({ canDelete: true });
        const changed = vi.fn();
        fixture.componentInstance.changed.subscribe(changed);
        await settle(fixture);
        const deleteButton = (): HTMLButtonElement | null | undefined =>
            cell(element, '11', 'actions')?.querySelector<HTMLButtonElement>('button[aria-label="Delete entry"]');

        confirmDelete.mockReturnValueOnce(of(false));
        deleteButton()?.click();
        await settle(fixture);
        expect(api.deleteEntry).not.toHaveBeenCalled();

        deleteButton()?.click();
        await settle(fixture);
        expect(confirmDelete).toHaveBeenLastCalledWith('profile_42');
        expect(api.deleteEntry).toHaveBeenCalledExactlyOnceWith(11);
        expect(changed).toHaveBeenCalledOnce();
    });
});

describe('KeyValueEntriesGridComponent sorting', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function manyEntries(query: EntriesQuery): Observable<EntriesPage> {
        return of({ count: 40, next: null, previous: null, results: query.table === 1 ? [RUN_ENTRY] : [] });
    }

    async function clickHeader(fixture: { detectChanges: () => void }, element: HTMLElement, colId: string) {
        element
            .querySelector<HTMLElement>(`.ag-header-cell[col-id="${colId}"]`)
            ?.querySelector<HTMLElement>('.ag-header-cell-label')
            ?.click();
        await settle(fixture);
    }

    it('asks for key ascending by default, flips the sorted column and starts a new column ascending, on page 1', async () => {
        const { fixture, element, api } = renderGrid({ getEntries: manyEntries });
        await settle(fixture);
        await goToPage(fixture, element, 2);
        expect(api.getEntries).toHaveBeenLastCalledWith(expect.objectContaining({ ordering: 'key', offset: 20 }));

        await clickHeader(fixture, element, 'key');
        expect(api.getEntries).toHaveBeenLastCalledWith(expect.objectContaining({ ordering: '-key', offset: 0 }));
        await clickHeader(fixture, element, 'updated_at');
        expect(api.getEntries).toHaveBeenLastCalledWith(expect.objectContaining({ ordering: 'updated_at' }));
        await clickHeader(fixture, element, 'updated_at');
        expect(api.getEntries).toHaveBeenLastCalledWith(expect.objectContaining({ ordering: '-updated_at' }));
        // "Modified By" sorts by the server's `session` ordering.
        await clickHeader(fixture, element, 'session');
        expect(api.getEntries).toHaveBeenLastCalledWith(expect.objectContaining({ ordering: 'session' }));
    });
});

describe('KeyValueEntriesGridComponent key search', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        vi.useRealTimers();
        vi.unstubAllGlobals();
    });

    it('sends the settled term, keeps it across a table switch and applies a cleared term at once', () => {
        vi.useFakeTimers();
        const { fixture, element, api } = renderGrid();
        const search = element.querySelector<HTMLInputElement>('.entries-grid__header app-search input');

        type(search, '  profile ');
        fixture.detectChanges();
        vi.advanceTimersByTime(299);
        fixture.detectChanges();
        expect(api.getEntries).not.toHaveBeenCalledWith(expect.objectContaining({ search: 'profile' }));
        vi.advanceTimersByTime(1);
        fixture.detectChanges();
        expect(api.getEntries).toHaveBeenLastCalledWith(expect.objectContaining({ table: 1, search: 'profile' }));

        fixture.componentRef.setInput('table', { ...TABLE, id: 2, name: 'orders' });
        fixture.detectChanges();
        expect(api.getEntries).toHaveBeenLastCalledWith(expect.objectContaining({ table: 2, search: 'profile' }));

        type(search, '');
        fixture.detectChanges();
        expect(api.getEntries).toHaveBeenLastCalledWith(expect.objectContaining({ search: '' }));
    });
});

describe('KeyValueEntriesGridComponent loading', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('drops the late answer of a page the user already left', async () => {
        const answers: Subject<EntriesPage>[] = [];
        const { fixture, element } = renderGrid({
            getEntries: () => {
                const answer = new Subject<EntriesPage>();
                answers.push(answer);
                return answer;
            },
        });
        await settle(fixture);
        answers[0].next({ count: 40, next: null, previous: null, results: [RUN_ENTRY] });
        await settle(fixture);

        await goToPage(fixture, element, 2);
        // Back to page 1 before page 2 answered: page 2's late answer must not land.
        await goToPage(fixture, element, 1);
        answers[1].next({ count: 40, next: null, previous: null, results: [HAND_EDITED_ENTRY] });
        await settle(fixture);
        expect(element.querySelector('.ag-row[row-id="12"]')).toBeNull();
    });

    it("drops the previous table's rows while the new table loads", async () => {
        const { fixture, element } = renderGrid({
            getEntries: (query) =>
                query.table === 1 ? of({ count: 1, next: null, previous: null, results: [RUN_ENTRY] }) : NEVER,
        });
        await settle(fixture);
        expect(element.querySelector('.ag-row[row-id="11"]')).not.toBeNull();

        fixture.componentRef.setInput('table', { ...TABLE, id: 2, name: 'orders' });
        await settle(fixture);
        expect(element.querySelector('.ag-row[row-id="11"]')).toBeNull();
    });
});

describe('KeyValueEntriesGridComponent copy key and value', () => {
    let writeText: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        writeText = vi.fn(() => Promise.resolve());
        // jsdom has no Clipboard API (nor ClipboardItem, so the copy falls back to writeText).
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    });
    afterEach(() => {
        vi.unstubAllGlobals();
        Reflect.deleteProperty(navigator, 'clipboard');
    });

    function copyButton(element: HTMLElement, ariaLabel: 'Copy key' | 'Copy value'): HTMLButtonElement | null {
        return element.querySelector<HTMLButtonElement>(`app-copy-button button[aria-label="${ariaLabel} (Ctrl+C)"]`);
    }

    it('copies the key, and the full value fetched as indented JSON, for read-only users too', async () => {
        const { fixture, element, api } = renderGrid({ entries: [RUN_ENTRY] });
        await settle(fixture);

        copyButton(element, 'Copy key')?.click();
        expect(writeText).toHaveBeenLastCalledWith('profile_42');

        copyButton(element, 'Copy value')?.click();
        await settle(fixture);
        expect(api.getEntry).toHaveBeenCalledWith(11);
        expect(writeText).toHaveBeenLastCalledWith('{\n  "plan": "pro"\n}');
    });

    it('copies a string value as its raw text, without JSON quotes', async () => {
        const { fixture, element } = renderGrid({
            entries: [RUN_ENTRY],
            getEntry: () => of({ ...RUN_ENTRY_FULL, value: 'hello "world"' }),
        });
        await settle(fixture);
        copyButton(element, 'Copy value')?.click();
        await settle(fixture);
        expect(writeText).toHaveBeenCalledWith('hello "world"');
    });
});
