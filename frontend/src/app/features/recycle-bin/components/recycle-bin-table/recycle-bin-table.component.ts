import { NgTemplateOutlet } from '@angular/common';
import {
    afterNextRender,
    Component,
    computed,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    linkedSignal,
    LOCALE_ID,
    model,
    output,
    untracked,
    viewChild,
    viewChildren,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import {
    ActivateButtonComponent,
    AppSvgIconComponent,
    CheckboxComponent,
    DeleteButtonComponent,
    FetchErrorStateComponent,
    FlowNodeListComponent,
    LoadingSpinnerComponent,
    NodeListItem,
    PaginationControlsComponent,
    resolveUserName,
    SelectComponent,
    SelectItem,
    SelectTriggerDirective,
    UserAvatarComponent,
} from '@shared/components';
import { TooltipOnOverflowDirective } from '@shared/directives';
import { UserSummary } from '@shared/models';
import { UserDatePipe } from '@shared/pipes';
import { formatInZone, getRelativeTime } from '@shared/utils';

import { UserPreferencesService } from '../../../../services/auth/user-preferences.service';
import { FileSizePipe } from '../../../../shared/pipes/file-size.pipe';
import {
    RECYCLE_BIN_CONTENT_LABELS,
    RECYCLE_BIN_CONTENT_VISUALS,
} from '../../constants/recycle-bin-contents.constants';
import { RECYCLE_BIN_DATE_FORMAT } from '../../constants/recycle-bin-dates.constants';
import { RECYCLE_BIN_SHOW_ALL_LIMIT } from '../../constants/recycle-bin-sources.constants';
import {
    RecycleBinContentGroup,
    RecycleBinDetail,
    RecycleBinFilterOption,
    RecycleBinItem,
    RecycleBinLoadStatus,
    RecycleBinPage,
    RecycleBinSort,
    RecycleBinSortDirection,
    RecycleBinSortField,
} from '../../models/recycle-bin.model';
import { documentFormatGroup, storageFormatGroup } from '../../utils/recycle-bin-contents.util';
import {
    COUNT_FILTER_OPTIONS,
    DEFAULT_SORT,
    INITIAL_COLUMN_DIRECTIONS,
    kindFilterNarrows,
} from '../../utils/recycle-bin-query.util';
import { isExpandableItem, RecycleBinRowContents, rowContents } from '../../utils/recycle-bin-rows.util';
import { purgeDate, timeLeftLabel } from '../../utils/recycle-bin-time.util';

// Widths follow the Secrets list (name flexes, the rest 128px, actions 96px).
const NAME_COLUMN = 'minmax(200px, 1fr)';
const DATA_COLUMN = '128px';
// A Kind switch's header names the bin shown ("Python tools"), so its column is sized to the longest name (bold
// capitals, about 9px a letter). Every row is its own grid, so `max-content` would not line up.
const KIND_SWITCH_MIN_WIDTH = 168;
const KIND_SWITCH_LETTER_WIDTH = 9;
const KIND_SWITCH_ICON_AND_PADDING = 56;
const ACTIONS_COLUMN = '96px';
// The same width as app-table's selection column.
const CHECKBOX_COLUMN = '2rem';
/** How the backend joins the parts of a text detail (recycle_bin/presentation.py, _collection_indexes). */
const DETAIL_PART_SEPARATOR = ' · ';
/** A user detail without a user: never recorded, or no longer in the organization. */
const UNKNOWN_USER = 'Unknown';

/** The bin list of one tab. Presentational: the tab decides what the buttons do. */
@Component({
    selector: 'app-recycle-bin-table',
    imports: [
        UserDatePipe,
        NgTemplateOutlet,
        ActivateButtonComponent,
        AppSvgIconComponent,
        CheckboxComponent,
        DeleteButtonComponent,
        FetchErrorStateComponent,
        FileSizePipe,
        FlowNodeListComponent,
        LoadingSpinnerComponent,
        MatTooltip,
        PaginationControlsComponent,
        SelectComponent,
        SelectTriggerDirective,
        TooltipOnOverflowDirective,
        UserAvatarComponent,
    ],
    templateUrl: './recycle-bin-table.component.html',
    styleUrls: ['./recycle-bin-table.component.scss'],
})
export class RecycleBinTableComponent {
    readonly items = input.required<RecycleBinItem[]>();
    readonly status = input.required<RecycleBinLoadStatus>();
    readonly canRestore = input(false);
    readonly canPurge = input(false);
    readonly pluralNoun = input.required<string>();
    readonly retentionDays = input<number | null>(null);
    /** Keys of rows with a restore or purge in flight; their buttons are disabled. */
    readonly pendingKeys = input<ReadonlySet<string>>(new Set());
    /** Paging of the list; `null` (or a single page) hides the paginator. */
    readonly page = input<RecycleBinPage | null>(null);
    /** Files (file / folder) and Tools (its header switches the bin); see recycleBinTabShowsKind. */
    readonly showKind = input(false);
    /** A checkbox column; off when the user can neither restore nor delete. */
    readonly selectable = input(false);
    readonly selectedKeys = input<ReadonlySet<string>>(new Set());
    readonly sort = input<RecycleBinSort>(DEFAULT_SORT);
    /** Each date column's own direction: what its arrow shows, sorted by it or not. */
    readonly columnDirections =
        input<Readonly<Record<RecycleBinSortField, RecycleBinSortDirection>>>(INITIAL_COLUMN_DIRECTIONS);
    /** A search or the kind filter is narrowing the list, so an empty list means "no match", not "empty bin". */
    readonly filtered = input(false);
    /** Rows whose "Show all" is loading; their button is disabled. */
    readonly loadingContentKeys = input<ReadonlySet<string>>(new Set());
    /** Title of the count column (each row's `contentsTotal`); `null` hides the column. */
    readonly countLabel = input<string | null>(null);
    /**
     * Kinds counted apart from the count column, each in a column right after it and in its own list when a
     * row opens (a flow's versions). Only with a count column.
     */
    readonly contentGroups = input<readonly RecycleBinContentGroup[]>([]);
    /** The chosen count range of the count column's filter; `null` for all. */
    readonly countFilter = input<string | null>(null);
    /** Options of the Kind column's filter; empty hides the filter. */
    readonly kindOptions = input<RecycleBinFilterOption[]>([]);
    /** The chosen kind option's value; `null` for all. */
    readonly kindFilter = input<string | null>(null);
    /**
     * The Kind filter switches between bins (Tools: Python / MCP tools): no "All", never marked as an
     * active filter, and an empty list keeps the table so the other bin stays one click away.
     */
    readonly kindSwitch = input(false);

    readonly restoreRequested = output<RecycleBinItem>();
    readonly purgeRequested = output<RecycleBinItem>();
    readonly retryRequested = output<void>();
    readonly pageRequested = output<number>();
    readonly selectionToggled = output<RecycleBinItem>();
    /** The header checkbox: `true` selects every row shown, `false` clears the selection. */
    readonly allToggled = output<boolean>();
    readonly sortRequested = output<RecycleBinSortField>();
    readonly kindFilterChanged = output<string | null>();
    readonly countFilterChanged = output<string | null>();
    /** "Show all" on a row whose contents were capped at 100. */
    readonly showAllRequested = output<RecycleBinItem>();
    /** Keys of the expanded rows; two-way, so the tab's "Expand all" can set them. */
    readonly expandedKeys = model<ReadonlySet<string>>(new Set());

    private readonly headerCheckbox = viewChild<CheckboxComponent>('headerCheckbox');
    private readonly tableWrapper = viewChild<ElementRef<HTMLElement>>('tableWrapper');
    private readonly rowElements = viewChildren<ElementRef<HTMLElement>>('rowElement');
    private readonly emptyState = viewChild<ElementRef<HTMLElement>>('emptyState');

    // Another page starts at its top: the rows scroll inside the table, which keeps its scroll
    // position when only its rows change.
    private readonly scrollToTopOnPageChange = effect(() => {
        this.page()?.current;
        const wrapper = this.tableWrapper()?.nativeElement;
        if (wrapper) wrapper.scrollTop = 0;
    });

    /** The row index `focusRowAfterReload` asked for, applied once the next list is shown. */
    private focusIndexAfterReload: number | null = null;
    private readonly focusRowOnReload = effect(() => {
        this.items();
        const index = this.focusIndexAfterReload;
        if (index === null) return;
        this.focusIndexAfterReload = null;
        untracked(() =>
            afterNextRender(
                () => {
                    const rows = this.rowElements();
                    const target = rows.length ? rows[Math.min(index, rows.length - 1)] : this.emptyState();
                    target?.nativeElement.focus();
                },
                { injector: this.injector }
            )
        );
    });

    protected readonly showActions = computed(() => this.canRestore() || this.canPurge());
    /** The content groups in effect: they split the count column, so a tab without one has none. */
    protected readonly groups = computed(() => (this.countLabel() === null ? [] : this.contentGroups()));
    /** Each row's counts and content lists, by key; built once per list, so the lists keep their inputs. */
    private readonly contentsByKey = computed(() => {
        const groups = this.groups();
        const countLabel = this.countLabel() ?? '';
        return new Map(this.items().map((item) => [item.key, rowContents(item, groups, countLabel)]));
    });
    private readonly kindSwitchColumn = computed(() => {
        const longestName = Math.max(...this.kindOptions().map((option) => option.name.length));
        const width = KIND_SWITCH_ICON_AND_PADDING + longestName * KIND_SWITCH_LETTER_WIDTH;
        return `${Math.max(KIND_SWITCH_MIN_WIDTH, width)}px`;
    });
    protected readonly gridTemplateColumns = computed(() =>
        [
            ...(this.selectable() ? [CHECKBOX_COLUMN] : []),
            NAME_COLUMN,
            ...(this.countLabel() ? [DATA_COLUMN] : []),
            ...this.groups().map(() => DATA_COLUMN),
            ...(this.showKind() ? [this.kindSwitch() ? this.kindSwitchColumn() : DATA_COLUMN] : []),
            DATA_COLUMN,
            DATA_COLUMN,
            ...(this.showActions() ? [ACTIONS_COLUMN] : []),
        ].join(' ')
    );
    protected readonly emptyHint = computed(() => {
        const days = this.retentionDays();
        const noun = this.pluralNoun();
        return days === null
            ? `Deleted ${noun} stay here for a while.`
            : `Deleted ${noun} stay here for ${days} ${days === 1 ? 'day' : 'days'}.`;
    });
    protected readonly allSelected = computed(() => {
        const items = this.items();
        return items.length > 0 && items.every((item) => this.selectedKeys().has(item.key));
    });
    protected readonly someSelected = computed(
        () => !this.allSelected() && this.items().some((item) => this.selectedKeys().has(item.key))
    );
    protected readonly kindFilterItems = computed<SelectItem<string | null>[]>(() => {
        const options = this.kindOptions();
        if (options.length === 0 || this.kindSwitch()) return options;
        return [{ name: 'All', value: null }, ...options];
    });
    protected readonly kindFilterActive = computed(() => kindFilterNarrows(this.kindFilter(), this.kindSwitch()));
    /** The chosen kind option; `undefined` for "All". */
    private readonly chosenKind = computed(() =>
        this.kindOptions().find((option) => option.value === this.kindFilter())
    );
    /** A switch names the bin shown ("Python tools"); a plain filter marks itself with "(1)" instead. */
    protected readonly kindHeaderLabel = computed(() => {
        const chosen = this.chosenKind();
        return this.kindSwitch() && chosen !== undefined ? chosen.name : 'Kind';
    });
    protected readonly kindHeaderAriaLabel = computed(() => {
        const chosen = this.chosenKind();
        return this.kindSwitch() && chosen !== undefined ? `Showing ${chosen.name}. Choose which kind to show` : null;
    });
    /** "The recycle bin is empty" replaces the table; not while a filter or a Kind switch could change that. */
    protected readonly showEmptyState = computed(
        () => this.items().length === 0 && !this.filtered() && !this.kindSwitch()
    );
    /** Why an empty table is empty: nothing matched, or (unfiltered, on a Kind switch) the chosen bin is. */
    protected readonly noResultsMessage = computed(() => {
        const chosen = this.chosenKind();
        return this.filtered() || chosen === undefined
            ? 'No items match the current search or filters.'
            : `No deleted ${chosen.name}.`;
    });
    protected readonly showPaginator = computed(() => {
        const page = this.page();
        return page !== null && page.totalCount > page.size;
    });
    /**
     * Rows opened at least once. A row's details and contents (up to 5,000 items, with their own search
     * and filter) render only from its first opening, and stay rendered after it closes, so the close
     * animation has something to shrink and reopening is instant. Only ever grows.
     */
    protected readonly renderedKeys = linkedSignal<ReadonlySet<string>, ReadonlySet<string>>({
        source: this.expandedKeys,
        computation: (expanded, previous) => {
            if (!previous) return new Set(expanded);
            const rendered = previous.value;
            if ([...expanded].every((key) => rendered.has(key))) return rendered;
            return new Set([...rendered, ...expanded]);
        },
    });

    protected readonly dateFormat = RECYCLE_BIN_DATE_FORMAT;
    protected readonly countFilterItems: SelectItem<string | null>[] = [
        { name: 'All', value: null },
        ...COUNT_FILTER_OPTIONS,
    ];
    protected readonly contentLabels = RECYCLE_BIN_CONTENT_LABELS;
    protected readonly contentVisuals = RECYCLE_BIN_CONTENT_VISUALS;
    protected readonly showAllLimit = RECYCLE_BIN_SHOW_ALL_LIMIT;
    protected readonly unknownUser = UNKNOWN_USER;

    private readonly locale = inject(LOCALE_ID);
    private readonly displayZone = inject(UserPreferencesService).displayZone;
    private readonly injector = inject(Injector);

    /**
     * A restore or delete reloads the list without the row whose button had the focus: once the next list
     * shows, the focus goes to the row at `index` (the one now in its place, or the last), or to the empty
     * message, rather than to the page.
     */
    focusRowAfterReload(index: number): void {
        this.focusIndexAfterReload = Math.max(0, index);
    }

    protected isExpandable(item: RecycleBinItem): boolean {
        return isExpandableItem(item);
    }

    protected isExpanded(item: RecycleBinItem): boolean {
        return this.expandedKeys().has(item.key);
    }

    protected isRendered(item: RecycleBinItem): boolean {
        return this.renderedKeys().has(item.key);
    }

    /**
     * Flow contents are nodes, as the import modal says; a collection's documents are filtered by format;
     * the other sources hold mixed kinds. A folder (storage) has no filter: it shows as a tree.
     */
    protected filterPlaceholder(item: RecycleBinItem): string {
        if (item.source === 'flow') return 'Select node type';
        return item.source === 'collection' ? 'Select format' : 'Select kind';
    }

    /**
     * Folders and collections are grouped by file format (PDF, MD…; plus Folder in a folder) rather than
     * by kind, where every item would be File / Document. The group is each item's label, and a
     * collection's filter options (a folder has no filter).
     */
    protected contentFilterGroup(item: RecycleBinItem): ((content: NodeListItem) => string) | null {
        if (item.source === 'storage') return storageFormatGroup;
        return item.source === 'collection' ? documentFormatGroup : null;
    }

    /** The row's count column, group columns and content lists. */
    protected contentsOf(item: RecycleBinItem): RecycleBinRowContents {
        // Every shown item has an entry; the fallback only types `Map.get` without a non-null assertion.
        return this.contentsByKey().get(item.key) ?? rowContents(item, this.groups(), this.countLabel() ?? '');
    }

    protected isLoadingContents(item: RecycleBinItem): boolean {
        return this.loadingContentKeys().has(item.key);
    }

    /** "Show all" until the row holds the most it can load; past that the list just says how many more. */
    protected canShowAll(item: RecycleBinItem): boolean {
        return item.contents.length < RECYCLE_BIN_SHOW_ALL_LIMIT;
    }

    protected onFilterChange(key: 'kind' | 'count', value: unknown): void {
        const chosen = typeof value === 'string' ? value : null;
        if (key === 'kind') this.kindFilterChanged.emit(chosen);
        else this.countFilterChanged.emit(chosen);
    }

    /** With anything selected the header checkbox clears the selection; with nothing, it selects every row. */
    protected onHeaderCheckboxChanged(): void {
        const selectAll = !this.allSelected() && !this.someSelected();
        // Clicking a "-" box makes the browser tick it. When that click clears the selection, `checked`
        // stays false, an unchanged binding, so the box's own state is set here (CheckboxComponent then
        // makes the native box match it).
        this.headerCheckbox()?.checked.set(selectAll);
        this.allToggled.emit(selectAll);
    }

    /** A column's own direction: each arrow moves only when its own column is clicked. */
    protected arrowDirection(field: RecycleBinSortField): RecycleBinSortDirection {
        return this.columnDirections()[field];
    }

    /** A text detail's full value, for the tooltip of a clamped line. */
    protected detailText(detail: RecycleBinDetail): string {
        return detail.format === 'text' ? detail.value : '';
    }

    /** A text detail's parts: the backend joins a list (a collection's index states) with " · ". */
    protected detailParts(detail: RecycleBinDetail): string[] {
        return detail.format === 'text' ? detail.value.split(DETAIL_PART_SEPARATOR) : [];
    }

    /** The user's display name, with the same fallback as authors elsewhere ("Unnamed user"). */
    protected userName(user: UserSummary): string {
        return resolveUserName(user);
    }

    protected isSelected(item: RecycleBinItem): boolean {
        return this.selectedKeys().has(item.key);
    }

    protected ariaSort(field: RecycleBinSortField): 'ascending' | 'descending' | null {
        const sort = this.sort();
        if (sort.field !== field) return null;
        return sort.direction === 'asc' ? 'ascending' : 'descending';
    }

    protected isPending(item: RecycleBinItem): boolean {
        return this.pendingKeys().has(item.key);
    }

    protected toggle(item: RecycleBinItem): void {
        if (!this.isExpandable(item)) return;
        this.expandedKeys.update((keys) => {
            const next = new Set(keys);
            if (next.has(item.key)) next.delete(item.key);
            else next.add(item.key);
            return next;
        });
    }

    /** Relative, like the Secrets list's "Updated"; the full date is in the cell's tooltip. */
    protected deletedLabel(item: RecycleBinItem): string {
        return getRelativeTime(item.deletedAt);
    }

    /** "6 d 5 h", counting down; whole days from the server until the retention setting has loaded. */
    protected timeLeftLabel(item: RecycleBinItem): string {
        const retentionDays = this.retentionDays();
        if (retentionDays === null) {
            if (item.daysLeft <= 0) return 'Today';
            return item.daysLeft === 1 ? '1 day' : `${item.daysLeft} days`;
        }
        return timeLeftLabel(item.deletedAt, retentionDays);
    }

    /** The cell's tooltip: the exact purge date, like the Deleted at cell shows its full date. */
    protected purgeTitle(item: RecycleBinItem): string {
        const retentionDays = this.retentionDays();
        if (retentionDays === null) return '';
        return `Deleted for good on ${formatInZone(
            purgeDate(item.deletedAt, retentionDays),
            this.dateFormat,
            this.locale,
            this.displayZone()
        )}`;
    }
}
