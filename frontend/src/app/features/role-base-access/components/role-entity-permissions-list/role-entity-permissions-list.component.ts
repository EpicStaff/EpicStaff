import {
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    input,
    signal,
    untracked,
    viewChildren,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ActionCode, RoleEntityPermissionRow } from '@shared/models';
import { catchError, finalize, forkJoin, Subscription, throwError } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { RoleAccessDraft } from '../../services/role-access-draft';
import { RoleAccessRowsLoader } from '../../services/role-access-rows-loader';
import {
    appliedSearchTerm,
    FlatEntityKind,
    ITEM_NOUNS_OF_RESOURCE,
    itemAccessCells,
    resourceOfEntityKind,
} from '../../utils/role-access.util';
import { RoleAccessCell, RoleAccessRowComponent } from '../role-access-row/role-access-row.component';
import { RoleItemsToolbarComponent } from '../role-items-toolbar/role-items-toolbar.component';

/** The items of one kind shown so far, in the order the list shows them. */
interface EntityGroup {
    kind: FlatEntityKind;
    rows: RoleEntityPermissionRow[];
    /** The page to load next; null once the last page is in. */
    nextPage: number | null;
    loading: boolean;
    /** What failed and what Retry repeats: loading the next page, or loading every item for "Reset all". */
    failedLoad: 'page' | 'resetAll' | null;
}

/** One row as the list draws it, from the draft. */
interface EntityRowView {
    row: RoleEntityPermissionRow;
    cells: RoleAccessCell[];
    isOwn: boolean;
    noAccess: boolean;
    resettable: boolean;
    /** aria-label and hover of the reset icon. */
    resetLabel: string;
}

/** Start loading the next page a little before its sentinel scrolls into view. */
const SENTINEL_MARGIN = '200px';

/** Group headings, shown when one type lists several kinds (tools: Python and MCP). */
const GROUP_LABELS: Partial<Record<FlatEntityKind, string>> = {
    python_tool: 'Python tools',
    mcp_tool: 'MCP tools',
};

/**
 * The single items of one resource type inside the role editor, each with the role's permissions on it. Every item the
 * admin can view is listed, a page at a time as the list scrolls. The rows and every edit live in `RoleAccessDraft`;
 * `RoleAccessRowsLoader` loads the pages into it; the list keeps which rows it shows, in what order, and their loading
 * state. The row for future items is projected in after the toolbar.
 */
@Component({
    selector: 'app-role-entity-permissions-list',
    imports: [MatTooltip, RoleAccessRowComponent, RoleItemsToolbarComponent],
    templateUrl: './role-entity-permissions-list.component.html',
    styleUrls: ['./role-entity-permissions-list.component.scss'],
})
export class RoleEntityPermissionsListComponent {
    /** The kinds of the type; tools pass `['python_tool', 'mcp_tool']` and get two groups. */
    readonly entityKinds = input.required<FlatEntityKind[]>();
    /** The actions an item of the type can hold (the catalog's `entity_actions`); every other column shows the dash. */
    readonly actions = input.required<readonly ActionCode[]>();
    readonly readonly = input(false);

    private readonly sentinels = viewChildren<ElementRef<HTMLElement>>('pageSentinel');

    protected readonly searchTerm = signal('');
    /** Every item of the list's kinds is being loaded for "Reset all". */
    protected readonly resettingAll = signal(false);
    private readonly groups = signal<EntityGroup[]>([]);
    private readonly appliedSearch = appliedSearchTerm(this.searchTerm);
    /** The kinds by value, so a caller passing a new array with the same kinds does not reload the list. */
    private readonly stableEntityKinds = computed(() => this.entityKinds(), {
        equal: (previous, current) => previous.join(',') === current.join(','),
    });
    private readonly holdable = computed(() => new Set(this.actions()));
    /** Every catalog action, in catalog order: the columns of every row of the table. */
    private readonly columns = computed(() => this.permissions.catalog()?.actions ?? []);
    protected readonly groupViews = computed(() =>
        this.groups().map((group) => ({
            ...group,
            label: this.entityKinds().length > 1 ? (GROUP_LABELS[group.kind] ?? group.kind) : null,
            rows: group.rows.map((row) => this.toRowView(group.kind, row)),
        }))
    );
    /** The texts that name the items of the type: "flow", "Reset all" and "Item-specific" hovers. */
    protected readonly texts = computed(() => {
        const { one, many } = ITEM_NOUNS_OF_RESOURCE[resourceOfEntityKind(this.stableEntityKinds()[0])] ?? {
            one: 'item',
            many: 'items',
        };
        return {
            future: `the future ${one} permissions`,
            resetAllHelp:
                `Sets every ${one} you can see back to the future ${one} permissions ` +
                `and removes the permissions set on single ${many}.`,
            itemSpecificHelp: `This ${one} has its own permissions, different from the future ${one} permissions.`,
        };
    });
    /** "Reset all" has something to reset: an own rule on any item of the kinds, loaded or not, whatever the search. */
    protected readonly hasOwnRules = computed(() =>
        this.stableEntityKinds().some((kind) => this.draft.hasOwnRules(kind))
    );

    private readonly reloadOnQueryChange = effect(() => {
        const source = this.rowsLoader.source();
        const kinds = this.stableEntityKinds();
        // The search is read here so that a new search reloads the list.
        this.appliedSearch();
        untracked(() => this.reload(source !== null, kinds));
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

    protected readonly rowsLoader = inject(RoleAccessRowsLoader);
    private readonly draft = inject(RoleAccessDraft);
    private readonly permissions = inject(PermissionsService);
    private readonly destroyRef = inject(DestroyRef);
    /** The page loads of the current search; a new search cancels them. "Reset all" loads apart from them. */
    private pageLoads = new Subscription();

    constructor() {
        this.destroyRef.onDestroy(() => this.pageLoads.unsubscribe());
    }

    protected onCellToggle(kind: FlatEntityKind, row: RoleEntityPermissionRow, action: ActionCode, on: boolean): void {
        this.draft.toggleItem(kind, row.entity_id, action, on);
    }

    protected resetRow(kind: FlatEntityKind, row: RoleEntityPermissionRow): void {
        this.draft.resetItem(kind, row.entity_id);
    }

    /** Every item of the list's kinds, the pages not loaded yet and the ones outside the search included: those are
     *  loaded into the draft first, since the save names each item it resets. A failed load resets nothing and shows
     *  under its group, with Retry. Another role or organization opened meanwhile stops the loads (the loader owns
     *  that), and nothing is reset. */
    protected resetAll(): void {
        if (this.resettingAll()) return;
        const kinds = this.stableEntityKinds();
        const resetKinds = (): void => kinds.forEach((kind) => this.draft.resetAll(kind));
        if (!this.appliedSearch() && this.groups().every((group) => group.nextPage === null)) {
            resetKinds();
            return;
        }
        this.resettingAll.set(true);
        kinds.forEach((kind) => this.updateGroup(kind, { failedLoad: null }));
        forkJoin(
            kinds.map((kind) =>
                this.rowsLoader.loadEveryEntityPage(kind).pipe(
                    catchError((error: unknown) => {
                        this.updateGroup(kind, { failedLoad: 'resetAll' });
                        return throwError(() => error);
                    })
                )
            )
        )
            .pipe(
                finalize(() => this.resettingAll.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({ next: resetKinds, error: () => undefined });
    }

    protected retry(kind: FlatEntityKind): void {
        const group = this.groups().find((candidate) => candidate.kind === kind);
        if (group?.failedLoad === 'resetAll') this.resetAll();
        else if (group?.nextPage) this.loadPage(kind, group.nextPage);
    }

    private toRowView(kind: FlatEntityKind, row: RoleEntityPermissionRow): EntityRowView {
        const view = this.draft.rowView(kind, row.entity_id);
        // A built-in role, or nothing the admin may give on this item: the row is shown as it is.
        const locked = this.readonly() || row.editable_actions.length === 0;
        return {
            row,
            cells: itemAccessCells(this.columns(), this.holdable(), row.name, view, locked),
            isOwn: view.isOwn,
            noAccess: view.isOwn && view.actions.size === 0,
            resettable: view.isOwn && !locked,
            resetLabel: `Reset ${row.name} to ${this.texts().future}.`,
        };
    }

    private reload(hasSource: boolean, kinds: FlatEntityKind[]): void {
        this.pageLoads.unsubscribe();
        this.pageLoads = new Subscription();
        this.groups.set(
            hasSource ? kinds.map((kind) => ({ kind, rows: [], nextPage: 1, loading: false, failedLoad: null })) : []
        );
        kinds.forEach((kind) => this.loadNextPage(kind));
    }

    private loadNextPage(kind: FlatEntityKind): void {
        const group = this.groups().find((candidate) => candidate.kind === kind);
        if (group?.nextPage && !group.loading && !group.failedLoad) this.loadPage(kind, group.nextPage);
    }

    private loadPage(kind: FlatEntityKind, page: number): void {
        this.updateGroup(kind, { loading: true, failedLoad: null });
        this.pageLoads.add(
            this.rowsLoader.loadEntityPage(kind, page, this.appliedSearch()).subscribe({
                next: (response) =>
                    this.groups.update((groups) =>
                        groups.map((group) =>
                            group.kind === kind
                                ? {
                                      ...group,
                                      rows: [...group.rows, ...response.results],
                                      nextPage: response.next ? page + 1 : null,
                                      loading: false,
                                  }
                                : group
                        )
                    ),
                error: () => this.updateGroup(kind, { loading: false, failedLoad: 'page' }),
            })
        );
    }

    private updateGroup(kind: FlatEntityKind, patch: Partial<EntityGroup>): void {
        this.groups.update((groups) => groups.map((group) => (group.kind === kind ? { ...group, ...patch } : group)));
    }
}
