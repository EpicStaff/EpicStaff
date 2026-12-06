import {
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    input,
    output,
    signal,
    untracked,
    viewChildren,
} from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, CheckboxComponent, SearchComponent } from '@shared/components';
import { ActionCode, CatalogAction, EntityKind, EntityPermissionChange, RoleEntityPermissionRow } from '@shared/models';
import { debounceTime, distinctUntilChanged, map, Subscription } from 'rxjs';

import { RoleEntityPermissionsApiService } from '../../services/admin/role-entity-permissions-api.service';

type FlatEntityKind = Exclude<EntityKind, 'file'>;

/** The items of one kind loaded so far. */
interface EntityGroup {
    kind: FlatEntityKind;
    rows: RoleEntityPermissionRow[];
    /** The page to load next; null once the last page is in. */
    nextPage: number | null;
    /** How many items the search finds in all; null until the first page is in. */
    total: number | null;
    loading: boolean;
    failed: boolean;
}

/** One row as the list shows it: the unsaved change wins over what the backend returned. */
interface EntityRowView {
    row: RoleEntityPermissionRow;
    actions: ReadonlySet<ActionCode>;
    isOwn: boolean;
    /** Built-in role, or nothing the admin may give on this item. */
    isReadOnly: boolean;
}

const PAGE_SIZE = 50;
const SEARCH_DEBOUNCE_MS = 300;
/** Start loading the next page a little before its sentinel scrolls into view. */
const SENTINEL_MARGIN = '200px';

/** Group headings, shown when one type lists several kinds (tools: Python and MCP). */
const GROUP_LABELS: Partial<Record<FlatEntityKind, string>> = {
    python_tool: 'Python tools',
    mcp_tool: 'MCP tools',
};

/**
 * The single items of one resource type inside the role editor, each with the role's actions on it. Every item the
 * admin can view is listed, 50 at a time as the list scrolls. Edits are not kept here: each one is emitted as
 * `ruleChange`, and the editor passes the collected changes back as `pendingChanges`, so they survive a reload of
 * the page or a new search.
 */
@Component({
    selector: 'app-role-entity-permissions-list',
    imports: [AppSvgIconComponent, ButtonComponent, CheckboxComponent, MatTooltip, SearchComponent],
    templateUrl: './role-entity-permissions-list.component.html',
    styleUrls: ['./role-entity-permissions-list.component.scss'],
})
export class RoleEntityPermissionsListComponent {
    /** The edited role; null while it is being created (no single-item rules until it is saved). */
    readonly roleId = input.required<number | null>();
    /** The kinds of the type; tools pass `['python_tool', 'mcp_tool']` and get two groups. */
    readonly entityKinds = input.required<FlatEntityKind[]>();
    /** The action columns, from the catalog: the actions the type supports on a single item. */
    readonly actions = input.required<CatalogAction[]>();
    /** The role's Default Actions of the type as edited in the dialog: what an item without an own rule follows. */
    readonly defaultActions = input.required<ReadonlySet<ActionCode>>();
    /** The unsaved changes of the role; an item listed here shows the change instead of the saved rule. */
    readonly pendingChanges = input<readonly EntityPermissionChange[]>([]);
    readonly readonly = input(false);
    /** The organization a built-in role is listed in; null for a custom role. */
    readonly orgId = input<number | null>(null);

    /** `actions: null` removes the item's own rule (back to the Default Actions); `[]` is "No access". */
    readonly ruleChange = output<{ entityKind: EntityKind; entityId: number; actions: ActionCode[] | null }>();

    private readonly sentinels = viewChildren<ElementRef<HTMLElement>>('pageSentinel');

    protected readonly searchTerm = signal('');
    private readonly groups = signal<EntityGroup[]>([]);
    private readonly appliedSearch = toSignal(
        toObservable(this.searchTerm).pipe(
            debounceTime(SEARCH_DEBOUNCE_MS),
            map((term) => term.trim()),
            distinctUntilChanged()
        ),
        { initialValue: '' }
    );
    /** The kinds by value, so a caller passing a new array with the same kinds does not reload the list. */
    private readonly stableEntityKinds = computed(() => this.entityKinds(), {
        equal: (previous, current) => previous.join(',') === current.join(','),
    });
    private readonly pendingByItem = computed(
        () => new Map(this.pendingChanges().map((change) => [itemKey(change.entity_kind, change.entity_id), change]))
    );
    protected readonly groupViews = computed(() =>
        this.groups().map((group) => ({
            ...group,
            label: this.entityKinds().length > 1 ? (GROUP_LABELS[group.kind] ?? group.kind) : null,
            rows: group.rows.map((row) => this.toRowView(group.kind, row)),
        }))
    );
    /** "Loaded N of M" while a group still has pages to load: "Reset all" reaches the loaded items only. */
    protected readonly loadedCaveat = computed(() => {
        const groups = this.groups();
        if (!groups.some((group) => group.nextPage !== null && group.total !== null)) return null;
        const loaded = groups.reduce((sum, group) => sum + group.rows.length, 0);
        const total = groups.reduce((sum, group) => sum + (group.total ?? 0), 0);
        return `Loaded ${loaded} of ${total} items. "Reset all to default" resets the loaded ones only.`;
    });
    protected readonly hasResettableRows = computed(() =>
        this.groupViews().some((group) => group.rows.some((view) => view.isOwn && !view.isReadOnly))
    );

    private readonly reloadOnQueryChange = effect(() => {
        const roleId = this.roleId();
        const kinds = this.stableEntityKinds();
        const orgId = this.orgId();
        const search = this.appliedSearch();
        untracked(() => this.reload(roleId, kinds, orgId, search));
    });

    /** Loads the next page of a group when the end of its rows scrolls into view. */
    private readonly loadNextPageOnSentinel = effect((onCleanup) => {
        const sentinels = this.sentinels();
        if (!sentinels.length || typeof IntersectionObserver === 'undefined') return;
        const observer = new IntersectionObserver(
            (entries) =>
                entries
                    .filter((entry) => entry.isIntersecting)
                    .forEach((entry) => {
                        const kind = (entry.target as HTMLElement).dataset['kind'] as FlatEntityKind | undefined;
                        if (kind) this.loadNextPage(kind);
                    }),
            { rootMargin: SENTINEL_MARGIN }
        );
        sentinels.forEach(({ nativeElement }) => observer.observe(nativeElement));
        onCleanup(() => observer.disconnect());
    });

    private readonly api = inject(RoleEntityPermissionsApiService);
    private query: { roleId: number; orgId: number | null; search: string } | null = null;
    private pageLoads = new Subscription();

    constructor() {
        inject(DestroyRef).onDestroy(() => this.pageLoads.unsubscribe());
    }

    protected isCellDisabled(view: EntityRowView, action: ActionCode): boolean {
        if (this.readonly() || view.isReadOnly) return true;
        // Taking an action away is always allowed; giving one needs the admin to hold it on the item.
        return !view.actions.has(action) && !view.row.editable_actions.includes(action);
    }

    /** Why a cell is greyed: only for an action the admin could give on other items but does not hold on this one. */
    protected cellTooltip(view: EntityRowView, action: CatalogAction): string {
        if (this.readonly() || view.isReadOnly || !this.isCellDisabled(view, action.code)) return '';
        return `You don't have ${action.label} on this item, so you can't give it`;
    }

    /** Strict View: ticking any action ticks View too; unticking View leaves the item with no actions. */
    protected onCellToggle(kind: FlatEntityKind, view: EntityRowView, action: ActionCode, checked: boolean): void {
        const next = new Set(view.actions);
        if (checked) {
            next.add(action).add(ActionCode.Read);
        } else if (action === ActionCode.Read) {
            next.clear();
        } else {
            next.delete(action);
        }
        this.ruleChange.emit({
            entityKind: kind,
            entityId: view.row.entity_id,
            actions: this.actions()
                .map((column) => column.code)
                .filter((code) => next.has(code)),
        });
    }

    protected resetRow(kind: FlatEntityKind, view: EntityRowView): void {
        this.ruleChange.emit({ entityKind: kind, entityId: view.row.entity_id, actions: null });
    }

    /** Resets the loaded items only: the pages not loaded yet are not known here. */
    protected resetAll(): void {
        for (const group of this.groupViews()) {
            for (const view of group.rows) {
                if (view.isOwn && !view.isReadOnly) this.resetRow(group.kind, view);
            }
        }
    }

    protected retry(kind: FlatEntityKind): void {
        const group = this.groups().find((candidate) => candidate.kind === kind);
        if (group?.nextPage) this.loadPage(kind, group.nextPage);
    }

    private toRowView(kind: FlatEntityKind, row: RoleEntityPermissionRow): EntityRowView {
        const pending = this.pendingByItem().get(itemKey(kind, row.entity_id));
        const isReadOnly = row.editable_actions.length === 0;
        if (pending) {
            const actions = pending.actions ?? [...this.defaultActions()];
            return { row, actions: new Set(actions), isOwn: pending.actions !== null, isReadOnly };
        }
        // A saved item without an own rule follows the Default Actions as the dialog has them now, saved or not.
        const actions = row.source === 'default_actions' ? this.defaultActions() : new Set(row.actions);
        return { row, actions, isOwn: row.source === 'own', isReadOnly };
    }

    private reload(roleId: number | null, kinds: FlatEntityKind[], orgId: number | null, search: string): void {
        this.pageLoads.unsubscribe();
        this.pageLoads = new Subscription();
        this.query = roleId === null ? null : { roleId, orgId, search };
        this.groups.set(
            roleId === null
                ? []
                : kinds.map((kind) => ({ kind, rows: [], nextPage: 1, total: null, loading: false, failed: false }))
        );
        kinds.forEach((kind) => this.loadNextPage(kind));
    }

    private loadNextPage(kind: FlatEntityKind): void {
        const group = this.groups().find((candidate) => candidate.kind === kind);
        if (group?.nextPage && !group.loading && !group.failed) this.loadPage(kind, group.nextPage);
    }

    private loadPage(kind: FlatEntityKind, page: number): void {
        const query = this.query;
        if (!query) return;
        this.updateGroup(kind, { loading: true, failed: false });
        this.pageLoads.add(
            this.api
                .listEntities(query.roleId, kind, {
                    page,
                    pageSize: PAGE_SIZE,
                    search: query.search || undefined,
                    orgId: query.orgId ?? undefined,
                })
                .subscribe({
                    next: (response) =>
                        this.groups.update((groups) =>
                            groups.map((group) =>
                                group.kind === kind
                                    ? {
                                          ...group,
                                          rows: [...group.rows, ...response.results],
                                          nextPage: response.next ? page + 1 : null,
                                          total: response.count,
                                          loading: false,
                                      }
                                    : group
                            )
                        ),
                    error: () => this.updateGroup(kind, { loading: false, failed: true }),
                })
        );
    }

    private updateGroup(kind: FlatEntityKind, patch: Partial<EntityGroup>): void {
        this.groups.update((groups) => groups.map((group) => (group.kind === kind ? { ...group, ...patch } : group)));
    }
}

function itemKey(kind: EntityKind, entityId: number): string {
    return `${kind}:${entityId}`;
}
