import { _IdGenerator } from '@angular/cdk/a11y';
import { NgTemplateOutlet } from '@angular/common';
import {
    afterRenderEffect,
    ChangeDetectionStrategy,
    Component,
    computed,
    ElementRef,
    inject,
    input,
    output,
    signal,
    untracked,
    viewChildren,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ButtonComponent,
    CheckboxComponent,
    HelpTooltipComponent,
    HintMessageComponent,
    SearchComponent,
} from '@shared/components';
import { TemplateContextDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, CatalogAction, CatalogResponse, ResourceCode } from '@shared/models';

import { ACTION_ICONS } from '../../constants/permission-table.constant';
import { ResettableRoleItems } from '../../models/resettable-role-items.model';
import { RoleAccessDraft, TopState } from '../../services/role-access-draft';
import { FLAT_ENTITY_KINDS_OF_RESOURCE, ITEM_NOUNS_OF_RESOURCE, ItemNouns } from '../../utils/role-access.util';
import {
    RoleAccessCell,
    RoleAccessCellState,
    RoleAccessRowComponent,
} from '../role-access-row/role-access-row.component';
import { RoleEntityPermissionsListComponent } from '../role-entity-permissions-list/role-entity-permissions-list.component';
import { RoleFileEntityPermissionsTreeComponent } from '../role-file-entity-permissions-tree/role-file-entity-permissions-tree.component';
import { PermissionMatrixGroup, PermissionMatrixRow } from './permission-matrix.model';
import { catalogMatrixGroups, permissionKey } from './permission-matrix.util';

/** One cell of the matrix: a row and one of its actions. */
interface MatrixCell {
    row: PermissionMatrixRow;
    action: ActionCode;
}

/** What the row for future items of a type is drawn from: the type, and its items (the list or the tree). */
interface DefaultActionsRowContext {
    $implicit: PermissionMatrixRow;
    items: ResettableRoleItems;
}

const CELL_STATES: Record<TopState, RoleAccessCellState> = { all: 'on', some: 'some', none: 'off' };

@Component({
    selector: 'app-permissions-table',
    templateUrl: './permissions-table.component.html',
    styleUrls: ['./permissions-table.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [
        AppSvgIconComponent,
        SearchComponent,
        CheckboxComponent,
        ButtonComponent,
        MatTooltipModule,
        NgTemplateOutlet,
        HelpTooltipComponent,
        HintMessageComponent,
        RoleAccessRowComponent,
        RoleEntityPermissionsListComponent,
        RoleFileEntityPermissionsTreeComponent,
        TemplateContextDirective,
        TooltipOnOverflowDirective,
    ],
})
export class PermissionsTableComponent {
    catalog = input.required<CatalogResponse>();
    /** Groups shown after the catalog's groups, with rows extensions add (see `ROLE_PERMISSION_EXTENSIONS`). Their
     *  columns are the catalog's actions; a row shows a cell only for its own actions. */
    extensionGroups = input<readonly PermissionMatrixGroup[]>([]);
    /** Every ticked cell (`<code>:<action>`): the future permissions of the catalog types and the extension cells. A
     *  catalog type's cells show its top state from `RoleAccessDraft`; this set drives the counts and the related
     *  permissions. */
    selectedPermissions = input.required<ReadonlySet<string>>();
    readonly = input(false);
    /** Set of `${resource}:${action}` keys the actor is NOT allowed to grant (ceiling rule).
     *  Ignored in readonly mode (all cells are already non-interactive). */
    disabledPermissions = input<ReadonlySet<string>>(new Set<string>());
    /** Why the backend refused a row's actions, by row code; shown under the row. */
    rowErrors = input<ReadonlyMap<string, string>>(new Map());
    /** Whether a type with rules on single items opens to show its future permissions and its items. */
    expandableRows = input(false);

    /** Extension cells to tick or clear; every other cell is a catalog type's, which the table sets in
     *  `RoleAccessDraft` itself. Ticking skips cells the actor cannot grant. */
    extensionCellsToggle = output<{ keys: string[]; select: boolean }>();
    /** "Select all" (every grantable extension cell) and "Clear all" (none): the extension cells to keep ticked. */
    extensionSelectionReplace = output<string[]>();
    /** A type row opened, by its code; emitted before its items are shown, so they can be asked for again. */
    resourceExpand = output<string>();

    /** Not Tab stops: a row takes the focus when its related-permission warning, and the button that had it, goes. */
    private readonly resourceRows = viewChildren<string, ElementRef<HTMLElement>>('resourceRow', { read: ElementRef });

    searchTerm = signal('');
    collapsedGroups = signal<Set<string>>(new Set());
    /** Missing-keys signatures whose related-permission warning the user dismissed within this dialog
     *  session. Only hides the warning — yellow borders on recommended checkboxes remain visible. */
    dismissedSignatures = signal<Set<string>>(new Set());
    lastToggledResources = signal<Set<string>>(new Set());
    lastShownPendingResourceCode = signal<string | null>(null);
    protected readonly expandedResources = signal<ReadonlySet<string>>(new Set());

    totalSelected = computed(() => this.selectedPermissions().size);

    private readonly groups = computed<PermissionMatrixGroup[]>(() => [
        ...catalogMatrixGroups(this.catalog()),
        ...this.extensionGroups(),
    ]);

    private readonly allRows = computed<PermissionMatrixRow[]>(() => this.groups().flatMap((group) => group.rows));

    /** Catalog rows show their top state from the draft; extension rows show their own selection. */
    private readonly catalogCodes = computed<ReadonlySet<string>>(
        () => new Set(this.catalog().resource_types.map((resourceType) => resourceType.code))
    );

    /** Every cell by its key. Row codes may contain `:` themselves, so a key is never split to find its cell. */
    private readonly cellsByKey = computed<ReadonlyMap<string, MatrixCell>>(
        () =>
            new Map(
                this.allRows().flatMap((row) =>
                    row.actions.map((action) => [permissionKey(row.code, action), { row, action }] as const)
                )
            )
    );

    filteredGroups = computed<PermissionMatrixGroup[]>(() => {
        const term = this.searchTerm().toLowerCase().trim();
        const hideEmpty = this.readonly();
        if (!term && !hideEmpty) return this.groups();
        return this.groups()
            .map((g) => ({
                ...g,
                rows: g.rows.filter((r) => {
                    if (term && !(r.label.toLowerCase().includes(term) || r.description.toLowerCase().includes(term))) {
                        return false;
                    }
                    if (hideEmpty && !this.hasGrantedPermission(r)) return false;
                    return true;
                }),
            }))
            .filter((g) => g.rows.length > 0);
    });

    groupCounts = computed(() => {
        const selected = this.selectedPermissions();
        return new Map(
            this.groups().map((g) => {
                let total = 0;
                let selectedCount = 0;
                for (const row of g.rows) {
                    for (const action of row.actions) {
                        total++;
                        if (selected.has(permissionKey(row.code, action))) selectedCount++;
                    }
                }
                return [g.key, { selected: selectedCount, total }];
            })
        );
    });

    /** The cells of every resource row: the type's top state, or an extension cell's tick. */
    protected readonly resourceCells = computed<ReadonlyMap<string, RoleAccessCell[]>>(
        () =>
            new Map(
                this.allRows().map((row) => [
                    row.code,
                    this.catalog().actions.map((action) =>
                        this.cell(row, action, CELL_STATES[this.cellState(row.code, action.code)], {
                            tooltip: row.actionDescriptions[action.code] ?? null,
                            ariaLabel: this.cellAriaLabel(row, action.code),
                            testId: `role-permission-${row.code}-${action.code}`,
                            recommended: this.recommendedSet().has(permissionKey(row.code, action.code)),
                        })
                    ),
                ])
            )
    );

    /** The cells of every type's future permissions row: what a new item gets. */
    protected readonly defaultActionsCells = computed<ReadonlyMap<string, RoleAccessCell[]>>(
        () =>
            new Map(
                this.allRows()
                    .filter((row) => row.expandable)
                    .map((row) => {
                        const defaults = this.draft.defaultActions(row.code);
                        return [
                            row.code,
                            this.catalog().actions.map((action) =>
                                this.cell(row, action, defaults.has(action.code) ? 'on' : 'off', {
                                    tooltip: null,
                                    ariaLabel: `${this.futurePermissionsLabel(row)}: ${this.actionLabel(action)}`,
                                })
                            ),
                        ];
                    })
            )
    );

    /** The cells of every group's BULK SELECT row: one action across every grantable row of the group. */
    protected readonly groupBulkCells = computed<ReadonlyMap<string, RoleAccessCell[]>>(
        () =>
            new Map(
                this.groups().map((group) => [
                    group.key,
                    this.catalog().actions.map((action): RoleAccessCell => {
                        const ariaLabel = `${this.actionLabel(action)} for all ${group.label}`;
                        if (!this.hasGroupApplicableAction(group, action.code)) {
                            return { action: action.code, state: 'absent', disabled: true, tooltip: null, ariaLabel };
                        }
                        return {
                            action: action.code,
                            state: CELL_STATES[this.headerState(this.groupActionCells(group, action.code))],
                            disabled: false,
                            tooltip: null,
                            ariaLabel,
                        };
                    }),
                ])
            )
    );

    /** The state of every resource row's select-all box, by row code. */
    protected readonly resourceSelectStates = computed<ReadonlyMap<string, TopState>>(
        () => new Map(this.allRows().map((row) => [row.code, this.headerState(rowCells(row))]))
    );

    /** The state of every group's select-all box, by group key. */
    protected readonly groupSelectStates = computed<ReadonlyMap<string, TopState>>(
        () => new Map(this.groups().map((group) => [group.key, this.headerState(group.rows.flatMap(rowCells))]))
    );

    private readonly relations = computed<Record<string, readonly string[]>>(() => {
        const map: Record<string, readonly string[]> = {};
        for (const row of this.allRows()) {
            for (const [action, cells] of Object.entries(row.recommendedWith)) {
                if (cells) map[`${row.code}:${action}`] = cells;
            }
        }
        return map;
    });

    readonly recommendedByResource = computed<Map<string, { triggers: string[]; missingKeys: string[] }>>(() => {
        if (this.readonly()) return new Map();
        const selected = this.selectedPermissions();
        const disabled = this.disabledPermissions();
        const applicable = this.applicableKeySet();
        const relations = this.relations();
        const cellsByKey = this.cellsByKey();
        const acc = new Map<string, { triggers: Set<string>; missing: Set<string> }>();
        for (const trigger of selected) {
            const deps = relations[trigger];
            if (!deps || deps.length === 0) continue;
            const resource = cellsByKey.get(trigger)?.row.code;
            if (resource === undefined) continue;
            const missing: string[] = [];
            for (const dep of deps) {
                if (selected.has(dep)) continue;
                if (disabled.has(dep)) continue;
                if (!applicable.has(dep)) continue;
                missing.push(dep);
            }
            if (missing.length === 0) continue;
            const entry = acc.get(resource) ?? { triggers: new Set<string>(), missing: new Set<string>() };
            entry.triggers.add(trigger);
            for (const k of missing) entry.missing.add(k);
            acc.set(resource, entry);
        }
        const result = new Map<string, { triggers: string[]; missingKeys: string[] }>();
        for (const [k, v] of acc) result.set(k, { triggers: [...v.triggers], missingKeys: [...v.missing] });
        return result;
    });

    /** Union of all missing recommended keys — drives the yellow highlighting and the global pending count. */
    readonly recommendedSet = computed<Set<string>>(() => {
        const set = new Set<string>();
        for (const entry of this.recommendedByResource().values()) {
            for (const key of entry.missingKeys) set.add(key);
        }
        return set;
    });

    private readonly missingKeysSignatureByResource = computed<Map<string, string>>(() => {
        const map = new Map<string, string>();
        for (const [resourceCode, entry] of this.recommendedByResource()) {
            map.set(resourceCode, [...entry.missingKeys].sort().join('|'));
        }
        return map;
    });

    private readonly consolidationWinners = computed<Set<string>>(() => {
        const lastToggled = this.lastToggledResources();
        const signatures = this.missingKeysSignatureByResource();
        const bySignature = new Map<string, { resourceCode: string; toggled: boolean }>();
        for (const row of this.allRows()) {
            const signature = signatures.get(row.code);
            if (!signature) continue;
            const toggled = lastToggled.has(row.code);
            const existing = bySignature.get(signature);
            if (!existing || (toggled && !existing.toggled)) {
                bySignature.set(signature, { resourceCode: row.code, toggled });
            }
        }
        return new Set([...bySignature.values()].map((winner) => winner.resourceCode));
    });

    readonly consolidatedRecommendations = computed<{ resourceCode: string; missingKeys: string[] }[]>(() => {
        const winners = this.consolidationWinners();
        const result: { resourceCode: string; missingKeys: string[] }[] = [];
        for (const [resourceCode, entry] of this.recommendedByResource()) {
            if (!winners.has(resourceCode)) continue;
            if (this.isRecommendationDismissed(resourceCode)) continue;
            result.push({ resourceCode, missingKeys: entry.missingKeys });
        }
        return result;
    });

    private readonly visibleRecommendationByResource = computed<Map<string, { missingKeys: string[] }>>(() => {
        const map = new Map<string, { missingKeys: string[] }>();
        for (const entry of this.consolidatedRecommendations()) map.set(entry.resourceCode, entry);
        return map;
    });

    readonly globalPendingCount = computed(() => this.recommendedSet().size);

    private readonly orderedPendingResourceCodes = computed<string[]>(() => {
        const winners = this.consolidationWinners();
        const codes: string[] = [];
        for (const row of this.allRows()) {
            if (winners.has(row.code) && !this.isRecommendationDismissed(row.code)) codes.push(row.code);
        }
        return codes;
    });

    readonly nextPendingResourceCode = computed<string | null>(() => {
        const ordered = this.orderedPendingResourceCodes();
        if (ordered.length === 0) return null;
        const lastShown = this.lastShownPendingResourceCode();
        const lastIndex = lastShown === null ? -1 : ordered.indexOf(lastShown);
        return ordered[(lastIndex + 1) % ordered.length];
    });

    private readonly resourceToGroupMap = computed<Map<string, string>>(() => {
        const map = new Map<string, string>();
        for (const group of this.groups()) {
            for (const row of group.rows) map.set(row.code, group.key);
        }
        return map;
    });

    /** A label for every cell key: `<row label>: <action label>`. */
    private readonly cellLabels = computed<Map<string, string>>(() => {
        const actionLabels = new Map(this.catalog().actions.map((action) => [action.code, action.label]));
        const map = new Map<string, string>();
        for (const row of this.allRows()) {
            for (const action of row.actions) {
                map.set(permissionKey(row.code, action), `${row.label}: ${actionLabels.get(action) ?? action}`);
            }
        }
        return map;
    });

    private readonly applicableKeySet = computed<ReadonlySet<string>>(() => new Set(this.cellsByKey().keys()));

    readonly gridTemplate = computed(
        () => `24px minmax(280px, 1fr) repeat(${this.catalog().actions.length}, 100px) 40px`
    );

    /** A new refusal brings its first row, in table order, into view; the rows shown later do not move the page. */
    private readonly firstRowErrorReveal = afterRenderEffect(() => {
        const errors = this.rowErrors();
        if (errors.size === 0) return;
        untracked(this.resourceRows)
            .find((row) => errors.has(row.nativeElement.dataset['resourceCode'] ?? ''))
            ?.nativeElement.scrollIntoView({ block: 'start', behavior: 'smooth' });
    });

    protected readonly flatEntityKinds = FLAT_ENTITY_KINDS_OF_RESOURCE;
    protected readonly filesResource: string = ResourceCode.Files;
    /** Types the context of the `defaultActionsRow` template; only its type is used. */
    protected readonly defaultActionsRowContext = {} as DefaultActionsRowContext;

    protected readonly draft = inject(RoleAccessDraft);
    private readonly hostEl = inject<ElementRef<HTMLElement>>(ElementRef);
    /** Makes the ids of this table's elements unique on the page. */
    private readonly idPrefix = inject(_IdGenerator).getId('permissions-table-');
    private scrollRequestId = 0;

    recommendationFor(resourceCode: string): { missingKeys: string[] } | undefined {
        return this.visibleRecommendationByResource().get(resourceCode);
    }

    /** Whether the related-permission warning for this resource's missing-keys signature has been dismissed. */
    isRecommendationDismissed(resourceCode: string): boolean {
        const signature = this.missingKeysSignatureByResource().get(resourceCode);
        return signature !== undefined && this.dismissedSignatures().has(signature);
    }

    isGroupCollapsed(groupKey: string): boolean {
        return this.collapsedGroups().has(groupKey);
    }

    toggleGroup(groupKey: string): void {
        this.collapsedGroups.update((set) => {
            const next = new Set(set);
            next.has(groupKey) ? next.delete(groupKey) : next.add(groupKey);
            return next;
        });
    }

    isChecked(resourceCode: string, actionCode: ActionCode): boolean {
        return this.selectedPermissions().has(permissionKey(resourceCode, actionCode));
    }

    /** Whether the group has at least one applicable & grantable cell for this action. */
    hasGroupApplicableAction(group: PermissionMatrixGroup, actionCode: ActionCode): boolean {
        const disabled = this.disabledPermissions();
        return this.groupActionCells(group, actionCode).some(
            ({ row }) => !disabled.has(permissionKey(row.code, actionCode))
        );
    }

    /** "Select all": every cell the actor can grant. */
    protected selectAll(): void {
        const disabled = this.disabledPermissions();
        const grantable = [...this.cellsByKey()].filter(([key]) => !disabled.has(key));
        this.setCells(
            grantable.filter(([, cell]) => this.isCatalogCell(cell)).map(([, cell]) => cell),
            true
        );
        this.extensionSelectionReplace.emit(
            grantable.filter(([, cell]) => !this.isCatalogCell(cell)).map(([key]) => key)
        );
    }

    /** "Clear all": every cell, also those the actor cannot grant, since taking an action away is always allowed. */
    protected clearAll(): void {
        this.setCells(
            [...this.cellsByKey().values()].filter((cell) => this.isCatalogCell(cell)),
            false
        );
        this.extensionSelectionReplace.emit([]);
    }

    /** Bulk-action click: the action across every applicable & grantable resource in the group; a "-" box gives it,
     *  as a top click does. */
    onGroupActionToggleClick(group: PermissionMatrixGroup, actionCode: ActionCode, select: boolean): void {
        if (this.readonly()) return;
        const disabled = this.disabledPermissions();
        const cells = this.groupActionCells(group, actionCode);
        this.lastToggledResources.set(
            new Set(
                cells.filter(({ row }) => !disabled.has(permissionKey(row.code, actionCode))).map(({ row }) => row.code)
            )
        );
        this.setCells(cells, select);
    }

    /**
     * Row-checkbox click: an empty row selects everything grantable; a "-" or fully-checked row clears it.
     * Every tri-state handler here sets the box's own state: clicking a "-" box makes the browser tick it,
     * and when the click clears instead, `[checked]` stays false — an unchanged binding Angular won't rewrite.
     */
    onResourceRowToggle(row: PermissionMatrixRow, checkbox: CheckboxComponent): void {
        if (this.readonly()) return;
        const select = this.resourceSelectStates().get(row.code) === 'none';
        checkbox.checked.set(select);
        this.lastToggledResources.set(new Set([row.code]));
        this.setCells(rowCells(row), select);
    }

    /** BULK SELECT row leading checkbox: toggle every applicable & grantable action in the group. */
    onGroupBulkToggle(group: PermissionMatrixGroup, checkbox: CheckboxComponent): void {
        if (this.readonly()) return;
        const select = this.groupSelectStates().get(group.key) === 'none';
        checkbox.checked.set(select);
        this.lastToggledResources.set(new Set(group.rows.map((row) => row.code)));
        this.setCells(group.rows.flatMap(rowCells), select);
    }

    /** A cell click: a top click on a catalog row (the draft ticks View with any action and clears every action
     *  with View), a tick on an extension row. */
    onPermissionCellToggle(row: PermissionMatrixRow, action: ActionCode, select: boolean): void {
        this.lastToggledResources.set(new Set([row.code]));
        if (this.isCatalogCell({ row, action })) {
            this.draft.toggleTop(row.code, action);
            return;
        }
        this.extensionCellsToggle.emit({ keys: [permissionKey(row.code, action)], select });
    }

    actionLabel(action: CatalogAction): string {
        return action.label || action.code.charAt(0).toUpperCase() + action.code.slice(1);
    }

    actionIcon(action: CatalogAction): string {
        return ACTION_ICONS[action.code] ?? 'circle';
    }

    keyLabel(key: string): string {
        return this.cellLabels().get(key) ?? key;
    }

    /** The id of a row's related-permission warning text, which its "Enable" and "Dismiss" buttons refer to. */
    protected relatedWarningId(resourceCode: string): string {
        return `${this.idPrefix}related-warning-${resourceCode}`;
    }

    /** The second line of a row whose ticked actions need more: "Also needs <row>: <action>, …". */
    protected relatedWarningText(missingKeys: readonly string[]): string {
        return `Also needs ${missingKeys.map((key) => this.keyLabel(key)).join(', ')}`;
    }

    onEnableResourceRecommended(resourceCode: string): void {
        const entry = this.recommendedByResource().get(resourceCode);
        if (!entry || entry.missingKeys.length === 0) return;
        const cellsByKey = this.cellsByKey();
        this.setCells(
            entry.missingKeys.flatMap((key) => cellsByKey.get(key) ?? []),
            true
        );
        this.focusResourceRow(resourceCode);
    }

    onDismissResourceRecommended(resourceCode: string): void {
        const signature = this.missingKeysSignatureByResource().get(resourceCode);
        if (!signature) return;
        this.dismissedSignatures.update((set) => {
            if (set.has(signature)) return set;
            const next = new Set(set);
            next.add(signature);
            return next;
        });
        this.focusResourceRow(resourceCode);
    }

    onShowNextPending(): void {
        const resourceCode = this.nextPendingResourceCode();
        if (!resourceCode) return;
        this.lastShownPendingResourceCode.set(resourceCode);
        this.lastToggledResources.set(new Set([resourceCode]));
        const groupKey = this.resourceToGroupMap().get(resourceCode);
        if (groupKey) {
            this.collapsedGroups.update((set) => {
                if (!set.has(groupKey)) return set;
                const next = new Set(set);
                next.delete(groupKey);
                return next;
            });
        }
        this.scrollToResourceWhenSettled(resourceCode);
    }

    /** A future permissions cell: what a new item of the type gets; no existing item changes. */
    protected onDefaultActionToggle(row: PermissionMatrixRow, action: ActionCode, on: boolean): void {
        this.lastToggledResources.set(new Set([row.code]));
        this.draft.toggleDefault(row.code, action, on);
    }

    protected onResourceExpandToggle(row: PermissionMatrixRow): void {
        const expanded = !this.isExpanded(row.code);
        this.expandedResources.update((set) => {
            const next = new Set(set);
            if (expanded) next.add(row.code);
            else next.delete(row.code);
            return next;
        });
        if (expanded) this.resourceExpand.emit(row.code);
    }

    protected isExpanded(resourceCode: string): boolean {
        return this.expandedResources().has(resourceCode);
    }

    protected expandLabel(row: PermissionMatrixRow): string {
        return `${this.isExpanded(row.code) ? 'Hide' : 'Show'} rules for single ${this.itemNouns(row).many}`;
    }

    /** The name of the row for future items: "Future flow permissions". */
    protected futurePermissionsLabel(row: PermissionMatrixRow): string {
        if (row.code === ResourceCode.Files) return 'Future file and folder permissions';
        return `Future ${this.itemNouns(row).one} permissions`;
    }

    protected defaultActionsHelp(row: PermissionMatrixRow): string {
        // The future permissions of Storage Files reach top-level items only; inside a folder an item follows the
        // folder.
        if (row.code === ResourceCode.Files) {
            return (
                'What this role gets on a future top-level file or folder. ' +
                'Changing it does not change existing files and folders.'
            );
        }
        const { one, many } = this.itemNouns(row);
        return `What this role gets on a future ${one}. Changing it does not change existing ${many}.`;
    }

    /** The hover of "Reset all" in the row for future items. */
    protected resetAllHelp(row: PermissionMatrixRow): string {
        // Inside a folder an item follows the folder, so a reset file or folder gets what it inherits.
        if (row.code === ResourceCode.Files) {
            return (
                'Reset all: Sets every file and folder you can see back to what it inherits ' +
                'and removes the permissions set on single files and folders.'
            );
        }
        const { one, many } = this.itemNouns(row);
        return (
            `Reset all: Sets every ${one} you can see back to the future ${one} permissions ` +
            `and removes the permissions set on single ${many}.`
        );
    }

    private cell(
        row: PermissionMatrixRow,
        action: CatalogAction,
        state: RoleAccessCellState,
        texts: Pick<RoleAccessCell, 'tooltip' | 'ariaLabel' | 'testId' | 'recommended'>
    ): RoleAccessCell {
        if (!row.actions.includes(action.code)) {
            return { action: action.code, state: 'absent', disabled: true, tooltip: null, ariaLabel: texts.ariaLabel };
        }
        return {
            action: action.code,
            state,
            disabled: this.disabledPermissions().has(permissionKey(row.code, action.code)),
            ...texts,
        };
    }

    /** The cell checkbox's name, `<row>: <action>`, with the description when the row has one (screen readers do not
     *  read the tooltip). */
    private cellAriaLabel(row: PermissionMatrixRow, actionCode: ActionCode): string {
        const name = this.keyLabel(permissionKey(row.code, actionCode));
        const description = row.actionDescriptions[actionCode];
        return description ? `${name}. ${description}` : name;
    }

    /**
     * Ticks or clears cells. Catalog cells are top clicks in the draft (a cell already in the asked state is left
     * alone); extension cells go to the owner. Ticking skips disabled cells; clearing reaches disabled catalog cells
     * too, since removing is always allowed (extension cells excepted: each extension judges its own).
     */
    private setCells(cells: readonly MatrixCell[], select: boolean): void {
        const disabled = this.disabledPermissions();
        const extensionKeys: string[] = [];
        for (const cell of cells) {
            const key = permissionKey(cell.row.code, cell.action);
            if (!this.isCatalogCell(cell)) {
                if (!disabled.has(key)) extensionKeys.push(key);
            } else if (!select || !disabled.has(key)) {
                this.draft.setTop(cell.row.code, cell.action, select);
            }
        }
        if (extensionKeys.length > 0) this.extensionCellsToggle.emit({ keys: extensionKeys, select });
    }

    private isCatalogCell(cell: MatrixCell): boolean {
        return this.catalogCodes().has(cell.row.code);
    }

    /** The cells of one action across the rows of a group that have it. */
    private groupActionCells(group: PermissionMatrixGroup, actionCode: ActionCode): MatrixCell[] {
        return group.rows.filter((row) => row.actions.includes(actionCode)).map((row) => ({ row, action: actionCode }));
    }

    private hasGrantedPermission(row: PermissionMatrixRow): boolean {
        return row.actions.some((action) => this.cellState(row.code, action) !== 'none');
    }

    /** A cell's state: a catalog type's top state (every item and the future permissions), an extension cell's tick.
     *  Every box of the table (cell, row, group, column) counts through this. */
    private cellState(resourceCode: string, actionCode: ActionCode): TopState {
        if (this.catalogCodes().has(resourceCode)) return this.draft.topState(resourceCode, actionCode);
        return this.isChecked(resourceCode, actionCode) ? 'all' : 'none';
    }

    private focusResourceRow(resourceCode: string): void {
        this.resourceRows()
            .find((row) => row.nativeElement.dataset['resourceCode'] === resourceCode)
            ?.nativeElement.focus();
    }

    private scrollToResourceWhenSettled(resourceCode: string, deadline = performance.now() + 1000): void {
        const requestId = ++this.scrollRequestId;
        const host = this.hostEl.nativeElement;
        requestAnimationFrame(() => {
            if (requestId !== this.scrollRequestId) return;
            const el = host.querySelector<HTMLElement>(`[data-resource-code="${resourceCode}"]`);
            if (!el) return;
            let lastTop = el.getBoundingClientRect().top;
            let stableFrames = 0;
            const step = (): void => {
                if (requestId !== this.scrollRequestId) return;
                const top = el.getBoundingClientRect().top;
                stableFrames = Math.abs(top - lastTop) < 0.5 ? stableFrames + 1 : 0;
                lastTop = top;
                if (stableFrames >= 3 || performance.now() >= deadline) {
                    // The row takes the focus, so the keyboard goes on from the row the warning is on.
                    el.focus({ preventScroll: true });
                    // The scrolling dialog body stops it below the sticky column headers (its scroll-padding-top).
                    el.scrollIntoView({ block: 'start', behavior: 'smooth' });
                    return;
                }
                requestAnimationFrame(step);
            };
            requestAnimationFrame(step);
        });
    }

    private itemNouns(row: PermissionMatrixRow): ItemNouns {
        const label = row.label.toLowerCase();
        return ITEM_NOUNS_OF_RESOURCE[row.code] ?? { one: label, many: label };
    }

    /** A header box over the cells, grantable ones only: "-" when any cell is "some" or the cells differ. */
    private headerState(cells: readonly MatrixCell[]): TopState {
        const disabled = this.disabledPermissions();
        const states = cells
            .filter(({ row, action }) => !disabled.has(permissionKey(row.code, action)))
            .map(({ row, action }) => this.cellState(row.code, action));
        if (states.length === 0 || states.every((state) => state === 'none')) return 'none';
        if (states.every((state) => state === 'all')) return 'all';
        return 'some';
    }
}

/** Every cell of a row. */
function rowCells(row: PermissionMatrixRow): MatrixCell[] {
    return row.actions.map((action) => ({ row, action }));
}
