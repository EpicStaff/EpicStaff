import { NgZone } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../../../../../services/auth/permissions.service';
import { StorageItem } from '../../../../../../models/storage.models';
import { StorageDragService } from '../../../../../../services/storage-drag.service';
import { filterStorageItems } from '../../../../../../utils/storage-file.utils';
import { StorageTreeComponent } from './storage-tree.component';

type ContextActionEvent = Parameters<StorageTreeComponent['contextAction']['emit']>[0];

interface FakeDataTransfer {
    dropEffect: string;
    effectAllowed: string;
    setData: () => void;
}

/** jsdom has no ResizeObserver; TooltipOnOverflowDirective needs one once rows render. */
function stubResizeObserver(): void {
    vi.stubGlobal(
        'ResizeObserver',
        class {
            observe(): void {}
            unobserve(): void {}
            disconnect(): void {}
        }
    );
}

/** Dispatches a native drag event; jsdom has no DragEvent, so its dataTransfer is a plain stand-in. */
function fireDrag(
    target: Element,
    type: 'dragstart' | 'dragover' | 'dragleave' | 'drop',
    relatedTarget: Element | null = null
): { event: Event; dataTransfer: FakeDataTransfer } {
    const dataTransfer: FakeDataTransfer = { dropEffect: '', effectAllowed: '', setData: () => {} };
    const event = new Event(type, { bubbles: true, cancelable: true });
    Object.defineProperty(event, 'dataTransfer', { value: dataTransfer });
    Object.defineProperty(event, 'relatedTarget', { value: relatedTarget });
    target.dispatchEvent(event);
    return { event, dataTransfer };
}

/** Right-clicks the rendered row of `path`, which opens the context menu for it. */
function rightClickRow(fixture: ComponentFixture<StorageTreeComponent>, path: string): void {
    fixture.detectChanges();
    const row = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(`[data-path="${path}"]`)!;
    row.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    fixture.detectChanges();
}

function menuLabels(fixture: ComponentFixture<StorageTreeComponent>): string[] {
    return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.storage-tree__context-menu-item')).map(
        (button) => button.textContent?.trim() ?? ''
    );
}

/**
 * reports/            (folder, expanded)
 *   reports/q1.csv
 *   reports/q2.csv
 * notes.txt
 * archive/            (folder, collapsed, loaded)
 *   archive/old.txt
 */
function buildTree(): { tree: StorageItem[]; nodes: Record<string, StorageItem> } {
    const q1: StorageItem = { id: 11, name: 'q1.csv', path: 'reports/q1.csv', type: 'file' };
    const q2: StorageItem = { id: 12, name: 'q2.csv', path: 'reports/q2.csv', type: 'file' };
    const reports: StorageItem = {
        id: 10,
        name: 'reports',
        path: 'reports',
        type: 'folder',
        isExpanded: true,
        children: [q1, q2],
    };
    const notes: StorageItem = { id: 20, name: 'notes.txt', path: 'notes.txt', type: 'file' };
    const old: StorageItem = { id: 31, name: 'old.txt', path: 'archive/old.txt', type: 'file' };
    const archive: StorageItem = {
        id: 30,
        name: 'archive',
        path: 'archive',
        type: 'folder',
        isExpanded: false,
        children: [old],
    };
    return { tree: [reports, notes, archive], nodes: { reports, q1, q2, notes, archive, old } };
}

describe('StorageTreeComponent drag and drop', () => {
    let fixture: ComponentFixture<StorageTreeComponent>;
    let storageDrag: StorageDragService;
    let emitted: ContextActionEvent[];
    let nodes: Record<string, StorageItem>;

    const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const row = (path: string): HTMLElement => host().querySelector<HTMLElement>(`[data-path="${path}"]`)!;
    const rowsWith = (modifier: string): string[] =>
        Array.from(host().querySelectorAll(`.storage-tree__item--${modifier}`)).map(
            (element) => element.getAttribute('data-path') ?? ''
        );
    const rootIsDropTarget = (): boolean =>
        host().querySelector('.storage-tree__list')!.classList.contains('storage-tree__list--drop-target-root');

    function act(action: () => void): void {
        action();
        fixture.detectChanges();
    }

    function select(path: string, modifiers: MouseEventInit = {}): void {
        act(() => row(path).dispatchEvent(new MouseEvent('click', { bubbles: true, ...modifiers })));
    }

    function startDrag(path: string): void {
        act(() => fireDrag(row(path), 'dragstart'));
    }

    beforeEach(() => {
        stubResizeObserver();
        TestBed.configureTestingModule({
            imports: [StorageTreeComponent],
            providers: [{ provide: PermissionsService, useValue: { can: () => true, canAny: () => true } }],
        });
        fixture = TestBed.createComponent(StorageTreeComponent);
        storageDrag = TestBed.inject(StorageDragService);

        const built = buildTree();
        nodes = built.nodes;
        fixture.componentRef.setInput('items', built.tree);

        emitted = [];
        fixture.componentInstance.contextAction.subscribe((event) => emitted.push(event));
        fixture.detectChanges();
    });

    afterEach(() => vi.unstubAllGlobals());

    it('resolves a file row to its parent folder: highlights it and moves into it on drop', () => {
        startDrag('notes.txt');

        const over = fireDrag(row('reports/q1.csv'), 'dragover');
        fixture.detectChanges();

        expect(over.event.defaultPrevented).toBe(true);
        expect(over.dataTransfer.dropEffect).toBe('move');
        expect(rowsWith('drop-target')).toEqual(['reports']);
        expect(rootIsDropTarget()).toBe(false);

        act(() => fireDrag(row('reports/q1.csv'), 'drop'));

        expect(emitted).toEqual([
            expect.objectContaining({ action: 'move', targetPath: 'reports', selectedItems: [nodes['notes']] }),
        ]);
        expect(storageDrag.isDragging()).toBe(false);
    });

    it("marks a row resolving to the dragged item's own folder as not droppable, without a false root outline", () => {
        startDrag('reports/q1.csv');

        const over = fireDrag(row('reports/q2.csv'), 'dragover');
        fixture.detectChanges();

        expect(over.dataTransfer.dropEffect).toBe('none');
        expect(rowsWith('drop-target')).toEqual([]);
        expect(rootIsDropTarget()).toBe(false);

        act(() => fireDrag(row('reports/q2.csv'), 'drop'));
        expect(emitted).toEqual([]);
    });

    it('treats a root-level file row as the root and moves there', () => {
        startDrag('reports/q1.csv');

        act(() => fireDrag(row('notes.txt'), 'dragover'));
        expect(rootIsDropTarget()).toBe(true);
        expect(rowsWith('drop-target')).toEqual([]);

        act(() => fireDrag(row('notes.txt'), 'drop'));
        expect(emitted).toEqual([expect.objectContaining({ action: 'move', targetPath: '/' })]);
    });

    it('lets external (OS file) drags bubble past rows and the list to the upload area', () => {
        const reachedUploadArea: string[] = [];
        host().addEventListener('dragover', (event) => reachedUploadArea.push(event.type));
        host().addEventListener('drop', (event) => reachedUploadArea.push(event.type));

        const over = fireDrag(row('reports/q1.csv'), 'dragover');
        fixture.detectChanges();
        act(() => fireDrag(row('reports/q1.csv'), 'drop'));

        expect(reachedUploadArea).toEqual(['dragover', 'drop']);
        expect(over.event.defaultPrevented).toBe(false);
        expect(rootIsDropTarget()).toBe(false);
        expect(emitted).toEqual([]);
    });

    it('drags the whole selection, including items inside a folder collapsed after selecting', () => {
        select('notes.txt');
        select('reports/q1.csv', { ctrlKey: true });
        act(() => host().querySelector<HTMLButtonElement>('[data-path="reports"] .storage-tree__chevron-btn')!.click());
        expect(host().querySelector('[data-path="reports/q1.csv"]')).toBeNull();

        startDrag('notes.txt');

        expect(storageDrag.dragged()).toBe(nodes['notes']);
        expect(
            storageDrag
                .draggedItems()
                .map((item) => item.path)
                .sort()
        ).toEqual(['notes.txt', 'reports/q1.csv']);

        act(() => fireDrag(row('archive'), 'drop'));
        expect(emitted).toHaveLength(1);
        expect(emitted[0].targetPath).toBe('archive');
        expect(emitted[0].selectedItems?.map((item) => item.path).sort()).toEqual(['notes.txt', 'reports/q1.csv']);
    });

    it('drags only the grabbed row when it is not part of the selection', () => {
        select('notes.txt');
        select('reports/q1.csv', { ctrlKey: true });

        startDrag('archive');

        expect(storageDrag.draggedItems()).toEqual([nodes['archive']]);
    });

    it('prunes the selection to items the tree still has after the data changes', () => {
        const selectionChanges: StorageItem[][] = [];
        fixture.componentInstance.selectionChange.subscribe((items) => selectionChanges.push(items));
        select('notes.txt');
        select('reports/q1.csv', { ctrlKey: true });

        // A refresh collapsed "reports" and dropped its children.
        const refreshed = buildTree().tree.map((node) =>
            node.path === 'reports' ? { ...node, isExpanded: false, children: undefined } : node
        );
        fixture.componentRef.setInput('items', refreshed);
        TestBed.inject(NgZone).run(() => TestBed.tick());

        expect(selectionChanges.at(-1)?.map((selected) => selected.path)).toEqual(['notes.txt']);
        startDrag('notes.txt');
        expect(storageDrag.draggedItems().map((item) => item.path)).toEqual(['notes.txt']);
    });

    it('keeps items hidden by a search selected, and still selected after the search is cleared', () => {
        const fullTree = fixture.componentInstance.items();
        fixture.componentRef.setInput('loadedItems', fullTree);
        select('notes.txt');
        select('reports/q1.csv', { ctrlKey: true });

        // Search hides q1: the tree shows a filtered view, but the loaded data is unchanged.
        fixture.componentRef.setInput('items', filterStorageItems(fullTree, 'notes'));
        TestBed.inject(NgZone).run(() => TestBed.tick());
        fixture.componentRef.setInput('items', fullTree);
        TestBed.inject(NgZone).run(() => TestBed.tick());
        fixture.detectChanges();

        expect(rowsWith('selected').sort()).toEqual(['notes.txt', 'reports/q1.csv']);

        // The drag set still covers the item the search hid.
        fixture.componentRef.setInput('items', filterStorageItems(fullTree, 'notes'));
        fixture.detectChanges();
        startDrag('notes.txt');
        expect(
            storageDrag
                .draggedItems()
                .map((item) => item.path)
                .sort()
        ).toEqual(['notes.txt', 'reports/q1.csv']);
    });

    it('offers "Add to collection…" only when the host enables it, and sends it the selection', () => {
        rightClickRow(fixture, 'notes.txt');
        expect(menuLabels(fixture)).not.toContain('Add to collection…');
        act(() => host().querySelector<HTMLElement>('.storage-tree__overlay')!.click());

        fixture.componentRef.setInput('enableKnowledgeImport', true);
        select('notes.txt');
        select('reports/q1.csv', { ctrlKey: true });
        rightClickRow(fixture, 'notes.txt');
        const addToCollection = Array.from(
            host().querySelectorAll<HTMLButtonElement>('.storage-tree__context-menu-item')
        ).find((button) => button.textContent?.trim() === 'Add to collection…')!;
        act(() => addToCollection.click());

        expect(emitted).toHaveLength(1);
        expect(emitted[0].action).toBe('add-to-collection');
        expect(emitted[0].selectedItems?.map((item) => item.path).sort()).toEqual(['notes.txt', 'reports/q1.csv']);
    });
});

describe('StorageTreeComponent folder click', () => {
    const name = (path: string): string => `.storage-tree__name[data-path="${path}"]`;
    const chevron = (path: string): string => `.storage-tree__item[data-path="${path}"] .storage-tree__chevron-btn`;

    beforeEach(() => stubResizeObserver());

    afterEach(() => vi.unstubAllGlobals());

    // `reports` starts open, `archive` closed, `empty` has nothing in it. The page clears its preview on a toggle,
    // so the toggle has to come before the selection.
    it.each<{
        when: string;
        clicks: [target: string, modifiers?: MouseEventInit][];
        events: string[];
        selected: string[];
        open: string[];
    }>([
        {
            when: 'a closed folder: opens and selects it',
            clicks: [[name('archive')]],
            events: ['toggled archive', 'selected archive'],
            selected: ['archive'],
            open: ['reports', 'archive'],
        },
        {
            when: 'a closed folder twice: closes it again',
            clicks: [[name('archive')], [name('archive')]],
            events: ['toggled archive', 'selected archive', 'toggled archive', 'selected archive'],
            selected: ['archive'],
            open: ['reports'],
        },
        {
            when: 'an open folder that is not selected: only selects it',
            clicks: [[name('reports')]],
            events: ['selected reports'],
            selected: ['reports'],
            open: ['reports'],
        },
        {
            when: 'an open folder deselected with Ctrl: only selects it again',
            clicks: [[name('reports')], [name('reports'), { ctrlKey: true }], [name('reports')]],
            events: ['selected reports', 'selected reports'],
            selected: ['reports'],
            open: ['reports'],
        },
        {
            when: 'an open folder among several selected rows: narrows the selection to it',
            clicks: [[name('notes.txt')], [name('reports'), { ctrlKey: true }], [name('reports')]],
            events: ['selected reports'],
            selected: ['reports'],
            open: ['reports'],
        },
        ...(['ctrlKey', 'metaKey', 'shiftKey'] as const).map((modifier) => ({
            when: `a closed folder with ${modifier}: only selects it`,
            clicks: [[name('archive'), { [modifier]: true }] as [string, MouseEventInit]],
            events: [],
            selected: ['archive'],
            open: ['reports'],
        })),
        {
            when: 'an empty folder: only selects it',
            clicks: [[name('empty')]],
            events: ['selected empty'],
            selected: ['empty'],
            open: ['reports'],
        },
        {
            when: 'the chevron: opens the folder without selecting it',
            clicks: [[chevron('archive')]],
            events: ['toggled archive'],
            selected: [],
            open: ['reports', 'archive'],
        },
    ])('$when', ({ clicks, events, selected, open }) => {
        TestBed.configureTestingModule({
            imports: [StorageTreeComponent],
            providers: [{ provide: PermissionsService, useValue: { can: () => true, canAny: () => true } }],
        });
        const fixture = TestBed.createComponent(StorageTreeComponent);
        const host = fixture.nativeElement as HTMLElement;
        const empty: StorageItem = { id: 40, name: 'empty', path: 'empty', type: 'folder', is_empty: true };
        fixture.componentRef.setInput('items', [...buildTree().tree, empty]);
        const emitted: string[] = [];
        fixture.componentInstance.folderToggled.subscribe((item) => emitted.push(`toggled ${item.path}`));
        fixture.componentInstance.folderSelected.subscribe((item) => emitted.push(`selected ${item.path}`));
        fixture.detectChanges();

        for (const [target, modifiers] of clicks) {
            host.querySelector(target)!.dispatchEvent(new MouseEvent('click', { bubbles: true, ...modifiers }));
            fixture.detectChanges();
        }

        const pathsOf = (selector: string): (string | null)[] =>
            Array.from(host.querySelectorAll(selector)).map((element) => element.getAttribute('data-path'));
        expect(emitted).toEqual(events);
        expect(pathsOf('.storage-tree__name[aria-pressed="true"]')).toEqual(selected);
        expect(pathsOf('.storage-tree__item:has([aria-expanded="true"].storage-tree__chevron-btn)')).toEqual(open);
    });
});

describe('StorageTreeComponent "Add to flow" permission', () => {
    beforeEach(() => {
        stubResizeObserver();
    });

    afterEach(() => vi.unstubAllGlobals());

    // Linking a file to a flow edits the flow, so the server asks for UPDATE on flows, not CREATE on files;
    // the dialog also lists the flows, which needs READ on them.
    it.each([
        {
            granted: 'read and update flows',
            grants: [`${ResourceCode.Flows}:${ActionCode.Read}`, `${ResourceCode.Flows}:${ActionCode.Update}`],
            offered: true,
        },
        {
            granted: 'read flows and create files',
            grants: [`${ResourceCode.Flows}:${ActionCode.Read}`, `${ResourceCode.Files}:${ActionCode.Create}`],
            offered: false,
        },
        {
            granted: 'update flows without reading them',
            grants: [`${ResourceCode.Flows}:${ActionCode.Update}`],
            offered: false,
        },
    ])('offers "Add to flow" only to a user who can read and update flows ($granted)', ({ grants, offered }) => {
        const can = (resource: ResourceCode, action: ActionCode): boolean => grants.includes(`${resource}:${action}`);
        TestBed.configureTestingModule({
            imports: [StorageTreeComponent],
            providers: [{ provide: PermissionsService, useValue: { can, canAny: () => false } }],
        });
        const fixture = TestBed.createComponent(StorageTreeComponent);
        fixture.componentRef.setInput('items', buildTree().tree);

        rightClickRow(fixture, 'notes.txt');

        expect(menuLabels(fixture).includes('Add to flow')).toBe(offered);
    });
});

describe('StorageTreeComponent sidebar toggle', () => {
    it.each([
        [true, 'Hide sidebar', 'true'],
        [false, 'Show sidebar', 'false'],
    ])(
        'with the sidebar open: %s, its header toggle is "%s" (aria-expanded %s) and asks to toggle it',
        (sidebarOpen, name, expanded) => {
            TestBed.configureTestingModule({
                imports: [StorageTreeComponent],
                providers: [{ provide: PermissionsService, useValue: { can: () => true, canAny: () => true } }],
            });
            const fixture = TestBed.createComponent(StorageTreeComponent);
            fixture.componentRef.setInput('items', []);
            fixture.componentRef.setInput('sidebarOpen', sidebarOpen);
            fixture.detectChanges();
            let closed = 0;
            fixture.componentInstance.closeSidebar.subscribe(() => closed++);

            const toggle = (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
                '.storage-tree__header app-sidebar-toggle-button button'
            )!;
            toggle.click();

            expect([toggle.getAttribute('aria-label'), toggle.getAttribute('aria-expanded'), closed]).toEqual([
                name,
                expanded,
                1,
            ]);
        }
    );
});
