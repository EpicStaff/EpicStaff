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
    output,
    signal,
    untracked,
    viewChildren,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, CheckboxComponent } from '@shared/components';
import {
    ActionCode,
    CatalogAction,
    EntityKind,
    EntityPermissionChange,
    RoleFileEntityPermissionRow,
} from '@shared/models';
import { Subscription } from 'rxjs';

import { RoleEntityPermissionsApiService } from '../../services/admin/role-entity-permissions-api.service';

/** The items directly in one folder, loaded the first time the folder opens. */
interface FolderContents {
    rows: RoleFileEntityPermissionRow[];
    loading: boolean;
    failed: boolean;
}

/** One file or folder as the tree shows it: the unsaved changes win over what the backend returned. */
interface FileRowView {
    row: RoleFileEntityPermissionRow;
    depth: number;
    isFolder: boolean;
    expanded: boolean;
    actions: ReadonlySet<ActionCode>;
    isOwn: boolean;
    /** The folder whose rule the item follows; null when it follows the Default Actions or has its own rule. */
    inheritedFrom: string | null;
    itemsInsideDiffer: boolean;
    /** Built-in role, or nothing the admin may give on this item. */
    isReadOnly: boolean;
    /** An unsaved reset of the folder with the rules inside: its boxes wait for the save (the backend takes a
     *  reset with the rules inside only without actions). */
    awaitsInsideReset: boolean;
}

/** A line of the tree: an item, or the state of a folder whose items are not in yet. `key` is unique in the tree. */
type TreeLine =
    | { kind: 'item'; key: string; view: FileRowView }
    | { kind: 'loading' | 'failed' | 'empty'; key: string; folderPath: string; depth: number };

type ActionColumn = Pick<CatalogAction, 'code' | 'label'>;

const ROOT_PATH = '';
/** The label of the Create column when the caller's columns do not carry it (the files catalog omits it). */
const CREATE_LABEL = 'Create';
const INDENT_PX = 20;

/**
 * The files and folders of the organization inside the role editor, as a tree whose folders load their items when
 * they are opened, each item with the role's actions on it. A folder may hold Create (upload and make sub-folders);
 * a file never does. Edits are not kept here: each one is emitted as `ruleChange`, and the editor passes the
 * collected changes back as `pendingChanges`.
 */
@Component({
    selector: 'app-role-file-entity-permissions-tree',
    imports: [AppSvgIconComponent, ButtonComponent, CheckboxComponent, MatTooltip],
    templateUrl: './role-file-entity-permissions-tree.component.html',
    styleUrls: ['./role-file-entity-permissions-tree.component.scss'],
})
export class RoleFileEntityPermissionsTreeComponent {
    /** The edited role; null while it is being created (no single-item rules until it is saved). */
    readonly roleId = input.required<number | null>();
    /** The action columns from the catalog (`entity_actions` of files); the tree adds Create on folders. */
    readonly actions = input.required<CatalogAction[]>();
    /** The role's Default Actions of files as edited in the dialog: what an item without any rule above it follows. */
    readonly defaultActions = input.required<ReadonlySet<ActionCode>>();
    /** The unsaved changes of the role; an item listed here shows the change instead of the saved rule. */
    readonly pendingChanges = input<readonly EntityPermissionChange[]>([]);
    readonly readonly = input(false);
    /** The organization a built-in role is listed in; null for a custom role. */
    readonly orgId = input<number | null>(null);

    /**
     * `actions: null` removes the item's own rule (it then follows the folder above or the Default Actions); `[]` is
     * "No access". `includeInside` (only with null, only on a folder) also removes every own rule inside the folder.
     */
    readonly ruleChange = output<{
        entityKind: EntityKind;
        entityId: number;
        actions: ActionCode[] | null;
        includeInside?: boolean;
    }>();

    private readonly resetButtons = viewChildren<ElementRef<HTMLButtonElement>>('resetButton');
    private readonly folderToggles = viewChildren<ElementRef<HTMLButtonElement>>('folderToggle');
    private readonly resetOptions = viewChildren<ElementRef<HTMLElement>>('resetOption');

    private readonly folders = signal<ReadonlyMap<string, FolderContents>>(new Map());
    private readonly expandedPaths = signal<ReadonlySet<string>>(new Set());
    /** The folder whose reset waits for the "also the rules inside" answer. */
    protected readonly resetPromptId = signal<number | null>(null);
    protected readonly resetInside = signal(false);

    private readonly fileColumns = computed<ActionColumn[]>(() =>
        this.actions().filter((action) => action.code !== ActionCode.Create)
    );
    protected readonly createColumn = computed<ActionColumn>(
        () =>
            this.actions().find((action) => action.code === ActionCode.Create) ?? {
                code: ActionCode.Create,
                label: CREATE_LABEL,
            }
    );
    protected readonly columns = computed(() => [...this.fileColumns(), this.createColumn()]);
    private readonly rowsByPath = computed(() => {
        const byPath = new Map<string, RoleFileEntityPermissionRow>();
        for (const contents of this.folders().values()) contents.rows.forEach((row) => byPath.set(row.path, row));
        return byPath;
    });
    private readonly pendingById = computed(
        () =>
            new Map(
                this.pendingChanges()
                    .filter((change) => change.entity_kind === 'file')
                    .map((change) => [change.entity_id, change])
            )
    );
    /** The folders the unsaved changes reset together with every own rule inside them. */
    private readonly insideResetPaths = computed(() => {
        const paths = new Set<string>();
        for (const row of this.rowsByPath().values()) {
            if (this.pendingById().get(row.entity_id)?.include_inside) paths.add(row.path);
        }
        return paths;
    });
    protected readonly lines = computed(() => {
        const lines: TreeLine[] = [];
        this.appendFolder(ROOT_PATH, 0, lines);
        return lines;
    });
    protected readonly rootState = computed(() => this.folders().get(ROOT_PATH));
    /** The top-level items "Reset all" reaches: folders holding a rule (own or inside), own files. */
    private readonly resettableTopLevel = computed(() =>
        (this.folders().get(ROOT_PATH)?.rows ?? [])
            .map((row) => this.toRowView(row, 0))
            .filter(
                (view) =>
                    !view.isReadOnly &&
                    !view.awaitsInsideReset &&
                    (view.isOwn || (view.isFolder && this.ownRulesInside(view) > 0))
            )
    );
    protected readonly hasResettableRows = computed(() => this.resettableTopLevel().length > 0);

    private readonly reloadOnRoleChange = effect(() => {
        const roleId = this.roleId();
        const orgId = this.orgId();
        untracked(() => this.reload(roleId, orgId));
    });

    private readonly api = inject(RoleEntityPermissionsApiService);
    private readonly injector = inject(Injector);
    private query: { roleId: number; orgId: number | null } | null = null;
    /** Every open folder load; a reload (another role or organization) cancels them all at once, which
     *  `takeUntilDestroyed` alone would not. */
    private folderLoads = new Subscription();

    constructor() {
        inject(DestroyRef).onDestroy(() => this.folderLoads.unsubscribe());
    }

    protected toggleFolder(view: FileRowView): void {
        const path = view.row.path;
        this.expandedPaths.update((paths) => {
            const next = new Set(paths);
            if (!next.delete(path)) next.add(path);
            return next;
        });
        if (!this.folders().has(path)) this.loadFolder(path);
    }

    protected retry(folderPath: string): void {
        this.loadFolder(folderPath);
    }

    /** Create is a folder action: a file row has no Create box. */
    protected hasCell(view: FileRowView, column: ActionColumn): boolean {
        return view.isFolder || column.code !== ActionCode.Create;
    }

    protected isCellDisabled(view: FileRowView, action: ActionCode): boolean {
        if (this.readonly() || view.isReadOnly || view.awaitsInsideReset) return true;
        // Taking an action away is always allowed; giving one needs the admin to hold it on the item.
        return !view.actions.has(action) && !view.row.editable_actions.includes(action);
    }

    /** Why a cell is greyed: only for an action the admin could give on other items but does not hold on this one. */
    protected cellTooltip(view: FileRowView, action: ActionColumn): string {
        if (this.readonly() || view.isReadOnly || !this.hasCell(view, action)) return '';
        if (view.awaitsInsideReset) return 'Save to change this folder';
        if (!this.isCellDisabled(view, action.code)) return '';
        return `You don't have ${action.label} on this item, so you can't give it`;
    }

    /**
     * Strict View: ticking any action ticks View too, except Create on a folder (an upload-only folder); unticking
     * View leaves the item with no actions.
     */
    protected onCellToggle(view: FileRowView, action: ActionCode, checked: boolean): void {
        const next = new Set(view.actions);
        if (checked) {
            next.add(action);
            if (action !== ActionCode.Create) next.add(ActionCode.Read);
        } else if (action === ActionCode.Read) {
            next.clear();
        } else {
            next.delete(action);
        }
        const columns = view.isFolder ? this.columns() : this.fileColumns();
        this.ruleChange.emit({
            entityKind: 'file',
            entityId: view.row.entity_id,
            actions: columns.map((column) => column.code).filter((code) => next.has(code)),
        });
    }

    /** A folder with own rules inside asks first whether they go too; anything else resets at once. */
    protected onReset(view: FileRowView): void {
        if (view.isFolder && this.ownRulesInside(view) > 0) {
            this.resetInside.set(false);
            this.resetPromptId.set(view.row.entity_id);
            afterNextRender(() => this.resetOptions()[0]?.nativeElement.querySelector('input')?.focus(), {
                injector: this.injector,
            });
            return;
        }
        this.ruleChange.emit({ entityKind: 'file', entityId: view.row.entity_id, actions: null });
    }

    protected confirmFolderReset(view: FileRowView): void {
        const includeInside = this.resetInside();
        this.closeResetPrompt(view.row.entity_id);
        if (includeInside) this.resetFolderWithInside(view.row);
        else this.ruleChange.emit({ entityKind: 'file', entityId: view.row.entity_id, actions: null });
    }

    protected cancelFolderReset(view: FileRowView): void {
        this.closeResetPrompt(view.row.entity_id);
    }

    /**
     * Spec 7.2 "Reset all to default / inherited": every top-level folder with the rules inside it, and every own
     * top-level file. Top-level items the admin cannot view are not listed, so their rules stay.
     */
    protected resetAll(): void {
        for (const view of this.resettableTopLevel()) {
            if (view.isFolder) this.resetFolderWithInside(view.row);
            else this.ruleChange.emit({ entityKind: 'file', entityId: view.row.entity_id, actions: null });
        }
    }

    /** Own rules inside the folder: the saved count (hidden ones included), at least the loaded ones shown "Own". */
    protected ownRulesInside(view: FileRowView): number {
        const loadedOwn = this.loadedViewsInside(view.row.path).filter((inside) => inside.isOwn).length;
        return Math.max(view.row.own_rules_inside, loadedOwn);
    }

    protected resetInsideLabel(view: FileRowView): string {
        const count = this.ownRulesInside(view);
        const rules = count === 1 ? 'the 1 rule' : `the ${count} rules`;
        // The saved count includes rules on items the admin cannot view; the loaded ones alone are all visible.
        if (view.row.own_rules_inside === 0) return `Also reset ${rules} inside this folder`;
        return `Also reset ${rules} inside this folder, ${count === 1 ? 'which you may not see' : 'some you may not see'}`;
    }

    protected isUploadOnly(view: FileRowView): boolean {
        return view.isFolder && view.actions.size === 1 && view.actions.has(ActionCode.Create);
    }

    protected folderLabel(path: string): string {
        return path.replace(/\/$/, '');
    }

    protected indent(depth: number): number {
        return depth * INDENT_PX;
    }

    /**
     * One change resets the folder and every saved rule inside it (hidden ones included). A loaded item inside
     * with an unsaved change gets its own reset, since the backend keeps a change named in the same save.
     */
    private resetFolderWithInside(folder: RoleFileEntityPermissionRow): void {
        this.ruleChange.emit({ entityKind: 'file', entityId: folder.entity_id, actions: null, includeInside: true });
        for (const row of this.rowsByPath().values()) {
            if (row.path !== folder.path && row.path.startsWith(folder.path) && this.pendingById().has(row.entity_id)) {
                this.ruleChange.emit({ entityKind: 'file', entityId: row.entity_id, actions: null });
            }
        }
    }

    /** Back to the folder's reset icon, or to its open/close button once the reset took the icon away. */
    private closeResetPrompt(folderId: number): void {
        this.resetPromptId.set(null);
        afterNextRender(
            () => {
                const byId = (buttons: readonly ElementRef<HTMLButtonElement>[]) =>
                    buttons.find((button) => button.nativeElement.dataset['entityId'] === String(folderId));
                (byId(this.resetButtons()) ?? byId(this.folderToggles()))?.nativeElement.focus();
            },
            { injector: this.injector }
        );
    }

    private appendFolder(folderPath: string, depth: number, lines: TreeLine[]): void {
        const contents = this.folders().get(folderPath);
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

    private loadedViewsInside(folderPath: string): FileRowView[] {
        return [...this.rowsByPath().values()]
            .filter((row) => row.path !== folderPath && row.path.startsWith(folderPath))
            .map((row) => this.toRowView(row, 0));
    }

    private toRowView(row: RoleFileEntityPermissionRow, depth: number): FileRowView {
        const isFolder = row.item_type === 'folder';
        const pending = this.pendingById().get(row.entity_id);
        const ancestors = ancestorPaths(row.path);
        const insideReset = ancestors.some((path) => this.insideResetPaths().has(path));
        const base = {
            row,
            depth,
            isFolder,
            expanded: isFolder && this.expandedPaths().has(row.path),
            itemsInsideDiffer: row.items_inside_differ && !insideReset && !pending?.include_inside,
            isReadOnly: row.editable_actions.length === 0,
            awaitsInsideReset: pending?.include_inside === true,
        };
        const ownActions = pending ? pending.actions : !insideReset && row.source === 'own' ? row.actions : null;
        if (ownActions)
            return { ...base, actions: this.shownOn(isFolder, ownActions), isOwn: true, inheritedFrom: null };
        const inherited = this.inheritedRule(ancestors);
        return {
            ...base,
            actions: this.shownOn(isFolder, inherited.actions),
            isOwn: false,
            inheritedFrom: inherited.from,
        };
    }

    /** The nearest folder above whose rule (saved or unsaved, and not reset) the item follows, else the defaults. */
    private inheritedRule(ancestors: string[]): { actions: Iterable<ActionCode>; from: string | null } {
        // Every folder above a shown item is loaded: the item was listed by opening it.
        for (const [index, path] of ancestors.entries()) {
            const ancestor = this.rowsByPath().get(path);
            const pending = ancestor && this.pendingById().get(ancestor.entity_id);
            if (pending?.actions) return { actions: pending.actions, from: path };
            const resetFromAbove = ancestors.slice(index + 1).some((above) => this.insideResetPaths().has(above));
            if (pending || resetFromAbove) continue;
            if (ancestor?.source === 'own') return { actions: ancestor.actions, from: path };
        }
        return { actions: this.defaultActions(), from: null };
    }

    /** A file never shows Create, whatever the folder above or the Default Actions hold. */
    private shownOn(isFolder: boolean, actions: Iterable<ActionCode>): ReadonlySet<ActionCode> {
        const shown = new Set(actions);
        if (!isFolder) shown.delete(ActionCode.Create);
        return shown;
    }

    private reload(roleId: number | null, orgId: number | null): void {
        this.folderLoads.unsubscribe();
        this.folderLoads = new Subscription();
        this.query = roleId === null ? null : { roleId, orgId };
        this.folders.set(new Map());
        this.expandedPaths.set(new Set());
        this.resetPromptId.set(null);
        if (roleId !== null) this.loadFolder(ROOT_PATH);
    }

    private loadFolder(folderPath: string): void {
        const query = this.query;
        if (!query) return;
        this.setFolder(folderPath, { rows: [], loading: true, failed: false });
        this.folderLoads.add(
            this.api.listFiles(query.roleId, folderPath, query.orgId ?? undefined).subscribe({
                next: (rows) => this.setFolder(folderPath, { rows, loading: false, failed: false }),
                error: () => this.setFolder(folderPath, { rows: [], loading: false, failed: true }),
            })
        );
    }

    private setFolder(folderPath: string, contents: FolderContents): void {
        this.folders.update((folders) => new Map(folders).set(folderPath, contents));
    }
}

/** The folders above a stored path, nearest first: `hr/sub/pay.csv` → `hr/sub/`, `hr/`. */
function ancestorPaths(path: string): string[] {
    const parts = path.replace(/\/$/, '').split('/').slice(0, -1);
    return parts.map((_, index) => `${parts.slice(0, parts.length - index).join('/')}/`);
}
