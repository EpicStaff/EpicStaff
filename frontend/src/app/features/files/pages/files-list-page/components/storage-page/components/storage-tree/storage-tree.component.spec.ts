import { NgZone } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { ActionCode } from '@shared/models';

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

/** A drag event the component's handlers can be called with directly. */
function fakeDragEvent(): { event: DragEvent } {
    const dataTransfer = { dropEffect: '', effectAllowed: '', setData: vi.fn() };
    return { event: { preventDefault: vi.fn(), stopPropagation: vi.fn(), dataTransfer } as unknown as DragEvent };
}

function click(modifiers: Partial<MouseEvent> = {}): MouseEvent {
    return { ctrlKey: false, metaKey: false, shiftKey: false, ...modifiers } as MouseEvent;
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

describe('StorageTreeComponent actions by the actions on each item', () => {
    let fixture: ComponentFixture<StorageTreeComponent>;

    beforeEach(() => {
        stubResizeObserver();
        // The role grants every Files action: only the items' own actions differ.
        TestBed.configureTestingModule({
            imports: [StorageTreeComponent],
            providers: [{ provide: PermissionsService, useValue: { can: () => true, canAny: () => true } }],
        });
        fixture = TestBed.createComponent(StorageTreeComponent);
    });

    afterEach(() => vi.unstubAllGlobals());

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function rowControls(path: string): string[] {
        const row = host().querySelector<HTMLElement>(`.storage-tree__item[data-path="${path}"]`)!;
        return Array.from(row.querySelectorAll('.storage-tree__hover-btn, .storage-tree__lock')).map(
            (control) => control.getAttribute('aria-label') ?? ''
        );
    }

    it.each([
        { case: 'without Edit hides Rename', actions: [ActionCode.Read, ActionCode.Delete], rename: false },
        { case: 'with Edit shows Rename', actions: [ActionCode.Read, ActionCode.Update], rename: true },
    ])('a file $case', ({ actions, rename }) => {
        const { tree, nodes } = buildTree();
        nodes['notes'].entity_actions_allowed = actions;
        fixture.componentRef.setInput('items', tree);

        rightClickRow(fixture, 'notes.txt');

        expect(menuLabels(fixture).includes('Rename')).toBe(rename);
    });

    it('disables the bulk delete while one selected item lacks Delete', () => {
        const { tree, nodes } = buildTree();
        nodes['q1'].entity_actions_allowed = [ActionCode.Read, ActionCode.Delete];
        nodes['q2'].entity_actions_allowed = [ActionCode.Read];
        fixture.componentRef.setInput('items', tree);
        fixture.detectChanges();
        const component = fixture.componentInstance;
        component.onItemClick(click(), nodes['q1']);
        component.onItemClick(click({ ctrlKey: true }), nodes['q2']);

        const deleteSelected = (): HTMLButtonElement => {
            host().querySelector<HTMLButtonElement>('.storage-tree__toolbar-btn[aria-label="More options"]')!.click();
            fixture.detectChanges();
            const button = Array.from(
                host().querySelectorAll<HTMLButtonElement>('.storage-tree__context-menu-item')
            ).find((item) => item.textContent?.trim() === 'Delete Selected')!;
            component.closeMoreMenu();
            return button;
        };

        const reasonOf = (button: HTMLButtonElement): string =>
            fixture.debugElement
                .query((element) => element.nativeElement === button.parentElement)
                .injector.get(MatTooltip).message;

        const refused = deleteSelected();
        expect(refused.disabled).toBe(true);
        expect(reasonOf(refused)).toBe("You can't delete 1 of the selected items");
        nodes['q2'].entity_actions_allowed = [ActionCode.Read, ActionCode.Delete];
        const allowed = deleteSelected();
        expect(allowed.disabled).toBe(false);
        expect(reasonOf(allowed)).toBe('');
    });

    it.each([
        { case: 'allows Create', folderActions: [ActionCode.Read, ActionCode.Create], offered: true },
        { case: 'does not allow Create', folderActions: [ActionCode.Read, ActionCode.Update], offered: false },
    ])('offers "Group" on items whose folder $case', ({ folderActions, offered }) => {
        const { tree, nodes } = buildTree();
        nodes['reports'].entity_actions_allowed = folderActions;
        nodes['q1'].entity_actions_allowed = [ActionCode.Read, ActionCode.Update];
        nodes['q2'].entity_actions_allowed = [ActionCode.Read, ActionCode.Update];
        fixture.componentRef.setInput('items', tree);
        fixture.detectChanges();
        fixture.componentInstance.onItemClick(click(), nodes['q1']);
        fixture.componentInstance.onItemClick(click({ ctrlKey: true }), nodes['q2']);

        rightClickRow(fixture, 'reports/q1.csv');

        expect(menuLabels(fixture).includes('Group')).toBe(offered);
    });

    it('does not let a folder seen by name only be dragged', () => {
        const { tree, nodes } = buildTree();
        nodes['archive'].limited = true;
        nodes['archive'].entity_actions_allowed = [];
        fixture.componentRef.setInput('items', tree);
        fixture.detectChanges();

        const draggable = (path: string): string | null =>
            host().querySelector(`.storage-tree__item[data-path="${path}"]`)!.getAttribute('draggable');
        expect(draggable('archive')).toBe('false');
        expect(draggable('notes.txt')).toBe('true');
    });

    it.each([
        { case: 'without Edit stays where it is', actions: [ActionCode.Read], moved: false },
        { case: 'with Edit is moved', actions: [ActionCode.Read, ActionCode.Update], moved: true },
    ])('a file dropped on a folder $case', ({ actions, moved }) => {
        const { tree, nodes } = buildTree();
        nodes['notes'].entity_actions_allowed = actions;
        fixture.componentRef.setInput('items', tree);
        fixture.detectChanges();
        const component = fixture.componentInstance;
        const emitted: ContextActionEvent[] = [];
        component.contextAction.subscribe((event) => emitted.push(event));

        component.onDragStart(fakeDragEvent().event, nodes['notes']);
        component.onDrop(fakeDragEvent().event, nodes['reports']);

        expect(emitted.map((event) => event.action)).toEqual(moved ? ['move'] : []);
    });

    it('shows a lock and no actions on a folder seen by name only, and only "Create folder" on a drop box', () => {
        const { tree, nodes } = buildTree();
        nodes['archive'].limited = true;
        nodes['archive'].entity_actions_allowed = [];
        nodes['reports'].upload_only = true;
        nodes['reports'].entity_actions_allowed = [ActionCode.Create];
        fixture.componentRef.setInput('items', tree);
        fixture.detectChanges();

        expect(rowControls('archive')).toEqual(['Shown by name only']);
        expect(rowControls('reports')).toEqual(['Create folder']);
        rightClickRow(fixture, 'reports');
        expect(menuLabels(fixture)).toEqual([]);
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
