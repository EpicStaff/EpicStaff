import { CdkMenu, CdkMenuItem } from '@angular/cdk/menu';
import { CdkConnectedOverlay, ConnectedPosition } from '@angular/cdk/overlay';
import {
    afterNextRender,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    signal,
    untracked,
    viewChild,
    viewChildren,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';
import { ActionCode, RoleFileEntityPermissionRow } from '@shared/models';
import { Subscription } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { RoleAccessDraft } from '../../services/role-access-draft';
import { RoleAccessRowsLoader } from '../../services/role-access-rows-loader';
import { appliedSearchTerm, itemAccessCells } from '../../utils/role-access.util';
import { RoleAccessCell, RoleAccessRowComponent } from '../role-access-row/role-access-row.component';
import { RoleItemsToolbarComponent } from '../role-items-toolbar/role-items-toolbar.component';

/** The items directly in one folder, loaded the first time the folder opens. */
interface FolderContents {
    rows: RoleFileEntityPermissionRow[];
    loading: boolean;
    failed: boolean;
}

/** One file or folder as the tree draws it, from the draft. */
interface FileRowView {
    row: RoleFileEntityPermissionRow;
    depth: number;
    isFolder: boolean;
    expanded: boolean;
    cells: RoleAccessCell[];
    isOwn: boolean;
    /** The folder whose rule the item follows; null when it follows the future permissions or has its own rule. */
    inheritedFrom: string | null;
    itemsInsideDiffer: boolean;
    /** Own rules inside the folder: the saved count (hidden ones included), at least the loaded ones shown
     *  "Item-specific". */
    ownRulesInside: number;
    uploadOnly: boolean;
    noAccess: boolean;
    /** The reset icon shows: on an own item, and on a folder with rules inside (it opens the reset menu). */
    resettable: boolean;
    /** Whether the folder's reset menu is open; null when its reset icon resets at once. */
    resetMenuOpen: boolean | null;
    /** aria-label and hover of the reset icon: back to the folder it is in, or to the future permissions. */
    resetLabel: string;
    /** Hover of the "Item-specific" tag. */
    itemSpecificHelp: string;
}

/** A search of the tree: the matches and the folders above them, as the folders that show them. */
interface FileSearch {
    term: string;
    /** By folder path (the root is `""`): the rows the search gave inside it. */
    folders: ReadonlyMap<string, FolderContents>;
    moreMatches: boolean;
}

/** The folder whose reset icon opened the reset menu, and that icon. */
interface FolderResetMenu {
    view: FileRowView;
    trigger: HTMLElement;
}

/** A line of the tree: an item, or the state of a folder whose items are not in yet. `key` is unique in the tree. */
type TreeLine =
    | { kind: 'item'; key: string; view: FileRowView }
    | { kind: 'loading' | 'failed' | 'empty'; key: string; folderPath: string; depth: number };

const ROOT_PATH = '';
const INDENT_PX = 20;
const RESET_ALL_HELP =
    'Sets every file and folder you can see back to what it inherits and removes the permissions set on single ' +
    'files and folders.';
const RESET_ALL_NOTE = '"Reset all" does not change the permissions of items you don\'t have access to.';
const MORE_MATCHES_NOTE = 'Showing the first 50 matches. Refine the search to see more.';

/** Under the reset icon, right edges aligned (the icon ends the row); above it when there is no room below. */
const RESET_MENU_POSITIONS: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 8 },
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -8 },
];

/**
 * The files and folders of the organization inside the role editor, as a tree whose folders load their items when
 * they are opened, each item with the role's permissions on it. A folder may hold Create (upload and make sub-folders);
 * a file never does. The rows and every edit live in `RoleAccessDraft`; `RoleAccessRowsLoader` loads folders and
 * searches into it; the tree keeps which folders are open and what each shows. A search shows the same tree, cut down
 * to the matches and the folders above them. The row for future items is projected in after the toolbar.
 */
@Component({
    selector: 'app-role-file-entity-permissions-tree',
    imports: [
        AppSvgIconComponent,
        CdkConnectedOverlay,
        CdkMenu,
        CdkMenuItem,
        MatTooltip,
        RoleAccessRowComponent,
        RoleItemsToolbarComponent,
    ],
    templateUrl: './role-file-entity-permissions-tree.component.html',
    styleUrls: ['./role-file-entity-permissions-tree.component.scss'],
})
export class RoleFileEntityPermissionsTreeComponent {
    /** The actions a file can hold (the catalog's `entity_actions` of files); a folder holds Create too. */
    readonly actions = input.required<readonly ActionCode[]>();
    readonly readonly = input(false);

    private readonly folderToggles = viewChildren<ElementRef<HTMLButtonElement>>('folderToggle');
    private readonly resetMenuPanel = viewChild(CdkMenu);

    protected readonly searchTerm = signal('');
    private readonly folders = signal<ReadonlyMap<string, FolderContents>>(new Map());
    private readonly expandedPaths = signal<ReadonlySet<string>>(new Set());
    /** The search shown, null without one; its folders open and close apart from the tree's own. */
    private readonly search = signal<FileSearch | null>(null);
    private readonly searchExpandedPaths = signal<ReadonlySet<string>>(new Set());
    private readonly appliedSearch = appliedSearchTerm(this.searchTerm);
    protected readonly resetMenu = signal<FolderResetMenu | null>(null);

    private readonly fileHoldable = computed(() => new Set(this.actions()));
    private readonly folderHoldable = computed(() => new Set([...this.actions(), ActionCode.Create]));
    /** Every catalog action, in catalog order: the columns of every row of the table. */
    private readonly columns = computed(() => this.permissions.catalog()?.actions ?? []);
    /** What the tree shows: the loaded folders, the search's folders over them during a search. A matched folder is
     *  not one of the search's, so it opens to its whole content. */
    private readonly shownFolders = computed(() => {
        const search = this.search();
        return search ? new Map([...this.folders(), ...search.folders]) : this.folders();
    });
    private readonly shownExpandedPaths = computed(() =>
        this.search() ? this.searchExpandedPaths() : this.expandedPaths()
    );
    /** Every loaded row, search rows included. */
    private readonly rowsByPath = computed(() => {
        const byPath = new Map<string, RoleFileEntityPermissionRow>();
        const contents = [...this.folders().values(), ...(this.search()?.folders.values() ?? [])];
        contents.forEach(({ rows }) => rows.forEach((row) => byPath.set(row.path, row)));
        return byPath;
    });
    /** Own items inside each folder, loaded ones only, by folder path. */
    private readonly loadedOwnRulesInside = computed(() => {
        const counts = new Map<string, number>();
        for (const row of this.rowsByPath().values()) {
            if (!this.draft.rowView('file', row.entity_id).isOwn) continue;
            for (const folderPath of foldersAbove(row.path)) counts.set(folderPath, (counts.get(folderPath) ?? 0) + 1);
        }
        return counts;
    });
    protected readonly lines = computed(() => {
        const lines: TreeLine[] = [];
        this.appendFolder(ROOT_PATH, 0, lines);
        return lines;
    });
    protected readonly rootState = computed(() => this.shownFolders().get(ROOT_PATH));
    /** The top-level items "Reset all" reaches: folders holding a rule (own or inside), own files. */
    private readonly resettableTopLevel = computed(() =>
        (this.folders().get(ROOT_PATH)?.rows ?? [])
            .map((row) => this.toRowView(row, 0))
            .filter((view) => view.resettable)
    );
    protected readonly hasResettableRows = computed(() => this.resettableTopLevel().length > 0);
    protected readonly notes = computed(() => [
        ...(this.readonly() ? [] : [RESET_ALL_NOTE]),
        ...(this.search()?.moreMatches ? [MORE_MATCHES_NOTE] : []),
    ]);
    protected readonly resetMenuPositions = RESET_MENU_POSITIONS;
    protected readonly resetAllHelp = RESET_ALL_HELP;

    private readonly reloadOnRoleChange = effect(() => {
        const hasSource = this.rowsLoader.source() !== null;
        untracked(() => this.reload(hasSource));
    });

    private readonly searchOnTermChange = effect(() => {
        const hasSource = this.rowsLoader.source() !== null;
        const term = this.appliedSearch();
        untracked(() => this.runSearch(hasSource ? term : ''));
    });

    protected readonly rowsLoader = inject(RoleAccessRowsLoader);
    private readonly draft = inject(RoleAccessDraft);
    private readonly permissions = inject(PermissionsService);
    private readonly injector = inject(Injector);
    /** Every open folder load; a reload (another role or organization) cancels them all at once, which
     *  `takeUntilDestroyed` alone would not. */
    private folderLoads = new Subscription();
    /** The search request in flight; a new term, role or organization cancels it. */
    private searchLoad = new Subscription();

    constructor() {
        inject(DestroyRef).onDestroy(() => {
            this.folderLoads.unsubscribe();
            this.searchLoad.unsubscribe();
        });
    }

    protected toggleFolder(view: FileRowView): void {
        const path = view.row.path;
        const expandedPaths = this.search() ? this.searchExpandedPaths : this.expandedPaths;
        expandedPaths.update((paths) => {
            const next = new Set(paths);
            if (!next.delete(path)) next.add(path);
            return next;
        });
        if (!this.shownFolders().has(path)) this.loadFolder(path);
    }

    protected retry(folderPath: string): void {
        const search = this.search();
        if (folderPath === ROOT_PATH && search) {
            this.runSearch(search.term);
            return;
        }
        this.loadFolder(folderPath);
    }

    protected onCellToggle(view: FileRowView, action: ActionCode, on: boolean): void {
        this.draft.toggleItem('file', view.row.entity_id, action, on);
    }

    /** A folder with own rules inside opens the reset menu (a second click closes it); anything else resets at once. */
    protected onReset(view: FileRowView, trigger: HTMLElement): void {
        if (view.ownRulesInside === 0) {
            this.draft.resetItem('file', view.row.entity_id);
            return;
        }
        if (this.resetMenu()?.trigger === trigger) {
            this.closeResetMenu();
            return;
        }
        this.resetMenu.set({ view, trigger });
    }

    protected onResetMenuAttached(): void {
        afterNextRender(() => this.resetMenuPanel()?.focusFirstItem('program'), { injector: this.injector });
    }

    protected resetFolder(includeInside: boolean): void {
        const menu = this.resetMenu();
        if (!menu) return;
        this.closeResetMenu();
        this.draft.resetItem('file', menu.view.row.entity_id, includeInside);
    }

    protected resetInsideLabel(view: FileRowView): string {
        const count = view.ownRulesInside;
        return `Reset folder and ${count} ${count === 1 ? 'rule' : 'rules'} inside`;
    }

    /**
     * "Reset all": every top-level folder with the rules inside it, and every own top-level file. The save reaches
     * only the items the admin can view; the rules of the others stay.
     */
    protected resetAll(): void {
        for (const view of this.resettableTopLevel()) {
            this.draft.resetItem('file', view.row.entity_id, view.isFolder);
        }
    }

    protected folderLabel(path: string): string {
        return path.replace(/\/$/, '');
    }

    protected indent(depth: number): number {
        return depth * INDENT_PX;
    }

    /** Tab leaves the menu as it leaves a menu its trigger opened: the menu closes and the focus is back on the reset
     *  icon now, before the browser moves it, so the Tab moves on from the icon. */
    protected leaveResetMenu(): void {
        const menu = this.resetMenu();
        if (!menu) return;
        this.resetMenu.set(null);
        menu.trigger.focus();
    }

    /** Back to the reset icon that opened the menu, or to the folder's open/close button once a reset took the icon
     *  away. */
    protected closeResetMenu(): void {
        const menu = this.resetMenu();
        if (!menu) return;
        this.resetMenu.set(null);
        afterNextRender(
            () => {
                if (menu.trigger.isConnected) {
                    menu.trigger.focus();
                    return;
                }
                this.folderToggles()
                    .find((button) => button.nativeElement.dataset['entityId'] === String(menu.view.row.entity_id))
                    ?.nativeElement.focus();
            },
            { injector: this.injector }
        );
    }

    private appendFolder(folderPath: string, depth: number, lines: TreeLine[]): void {
        const contents = this.shownFolders().get(folderPath);
        if (!contents) return;
        if (folderPath !== ROOT_PATH) {
            if (contents.loading) lines.push({ kind: 'loading', key: `loading:${folderPath}`, folderPath, depth });
            else if (contents.failed) lines.push({ kind: 'failed', key: `failed:${folderPath}`, folderPath, depth });
            else if (contents.rows.length === 0)
                lines.push({ kind: 'empty', key: `empty:${folderPath}`, folderPath, depth });
        }
        for (const row of contents.rows) {
            const view = this.toRowView(row, depth);
            lines.push({ kind: 'item', key: `item:${row.entity_id}`, view });
            if (view.expanded) this.appendFolder(row.path, depth + 1, lines);
        }
    }

    private toRowView(row: RoleFileEntityPermissionRow, depth: number): FileRowView {
        const isFolder = row.item_type === 'folder';
        const view = this.draft.rowView('file', row.entity_id);
        // A built-in role, or nothing the admin may give on this item: the row is shown as it is.
        const locked = this.readonly() || row.editable_actions.length === 0;
        const holdable = isFolder ? this.folderHoldable() : this.fileHoldable();
        const ownRulesInside = isFolder
            ? Math.max(row.own_rules_inside, this.loadedOwnRulesInside().get(row.path) ?? 0)
            : 0;
        return {
            row,
            depth,
            isFolder,
            expanded: isFolder && this.shownExpandedPaths().has(row.path),
            cells: itemAccessCells(this.columns(), holdable, row.name, view, locked),
            isOwn: view.isOwn,
            inheritedFrom: view.inheritedFrom,
            itemsInsideDiffer: view.itemsInsideDiffer,
            ownRulesInside,
            uploadOnly: isFolder && view.actions.size === 1 && view.actions.has(ActionCode.Create),
            noAccess: view.isOwn && view.actions.size === 0,
            resettable: !locked && (view.isOwn || ownRulesInside > 0),
            resetMenuOpen: ownRulesInside > 0 ? this.resetMenu()?.view.row.entity_id === row.entity_id : null,
            resetLabel: this.resetLabel(row),
            itemSpecificHelp: `This ${isFolder ? 'folder' : 'file'} has its own permissions, different from what it would inherit.`,
        };
    }

    /** A nested item resets to the folder it is in, named as the "Inherited from" tag names it; a top-level item to
     *  the future permissions. */
    private resetLabel(row: RoleFileEntityPermissionRow): string {
        const path = this.folderLabel(row.path);
        const folderEnd = path.lastIndexOf('/');
        return folderEnd < 0
            ? `Reset ${row.name} to the future file and folder permissions.`
            : `Reset ${row.name} to ${path.slice(0, folderEnd)}/`;
    }

    private reload(hasSource: boolean): void {
        this.folderLoads.unsubscribe();
        this.folderLoads = new Subscription();
        this.folders.set(new Map());
        this.expandedPaths.set(new Set());
        this.resetMenu.set(null);
        if (hasSource) this.loadFolder(ROOT_PATH);
    }

    /** An empty term shows the tree again, its folders opened and closed as before the search. */
    private runSearch(term: string): void {
        this.searchLoad.unsubscribe();
        this.resetMenu.set(null);
        if (!term) {
            this.search.set(null);
            return;
        }
        this.setSearchRoot(term, { rows: [], loading: true, failed: false });
        this.searchLoad = this.rowsLoader.searchFiles(term).subscribe({
            next: (found) => {
                const folders = searchFolders(found.results);
                this.search.set({ term, folders, moreMatches: found.more_matches });
                this.searchExpandedPaths.set(new Set([...folders.keys()].filter((path) => path !== ROOT_PATH)));
            },
            error: () => this.setSearchRoot(term, { rows: [], loading: false, failed: true }),
        });
    }

    private setSearchRoot(term: string, root: FolderContents): void {
        this.search.set({ term, folders: new Map([[ROOT_PATH, root]]), moreMatches: false });
    }

    private loadFolder(folderPath: string): void {
        this.setFolder(folderPath, { rows: [], loading: true, failed: false });
        this.folderLoads.add(
            this.rowsLoader.loadFolder(folderPath).subscribe({
                next: (rows) => this.setFolder(folderPath, { rows, loading: false, failed: false }),
                error: () => this.setFolder(folderPath, { rows: [], loading: false, failed: true }),
            })
        );
    }

    private setFolder(folderPath: string, contents: FolderContents): void {
        this.folders.update((folders) => new Map(folders).set(folderPath, contents));
    }
}

/**
 * The rows of a search as the folders that show them: each row in the nearest folder above it that the search gave,
 * else at the top level (a folder above a match is missing when the admin cannot view it), in the order a folder
 * listing has: folders first, then by name.
 */
function searchFolders(rows: readonly RoleFileEntityPermissionRow[]): Map<string, FolderContents> {
    const folderPaths = new Set(rows.filter((row) => row.item_type === 'folder').map((row) => row.path));
    const rowsByFolder = new Map<string, RoleFileEntityPermissionRow[]>([[ROOT_PATH, []]]);
    for (const row of rows) {
        const folderPath = nearestFolderAbove(row.path, folderPaths);
        rowsByFolder.set(folderPath, [...(rowsByFolder.get(folderPath) ?? []), row]);
    }
    return new Map(
        [...rowsByFolder].map(([path, folderRows]) => [
            path,
            { rows: folderRows.sort(inListingOrder), loading: false, failed: false },
        ])
    );
}

/** The nearest of `folderPaths` above the item at `path`; the root when none is. */
function nearestFolderAbove(path: string, folderPaths: ReadonlySet<string>): string {
    return foldersAbove(path).find((folderPath) => folderPaths.has(folderPath)) ?? ROOT_PATH;
}

/** The paths of the folders above the item at `path`, nearest first (folder paths end in "/"). */
function foldersAbove(path: string): string[] {
    const segments = path.replace(/\/$/, '').split('/');
    const folderPaths: string[] = [];
    for (let length = segments.length - 1; length > 0; length--)
        folderPaths.push(`${segments.slice(0, length).join('/')}/`);
    return folderPaths;
}

/** As the backend orders a folder: folders first, then by name ignoring case, then by id. */
function inListingOrder(first: RoleFileEntityPermissionRow, second: RoleFileEntityPermissionRow): number {
    const folderFirst = Number(second.item_type === 'folder') - Number(first.item_type === 'folder');
    return (
        folderFirst ||
        first.name.localeCompare(second.name, undefined, { sensitivity: 'base' }) ||
        first.entity_id - second.entity_id
    );
}
