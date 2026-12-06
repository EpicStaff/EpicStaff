import { NgTemplateOutlet } from '@angular/common';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    ElementRef,
    inject,
    input,
    output,
    signal,
    TemplateRef,
    viewChildren,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, CheckboxComponent, SearchComponent } from '@shared/components';
import { ActionCode, CatalogAction, CatalogResponse, ResourceCode } from '@shared/models';

import { ACTION_ICONS } from '../../constants/permission-table.constant';
import { PermissionMatrixGroup, PermissionMatrixRow, ResourceActionState } from './permission-matrix.model';
import { catalogMatrixGroups, permissionKey } from './permission-matrix.util';

type TriState = 'checked' | 'indeterminate' | 'empty';

/** What "new {items}" reads as, by resource type; any other type falls back to its lowercased label. */
const ITEMS_NOUN: Partial<Record<string, string>> = {
    [ResourceCode.Flows]: 'flows',
    [ResourceCode.Agents]: 'agents',
    [ResourceCode.Tools]: 'tools',
    [ResourceCode.KnowledgeSources]: 'knowledge sources',
    [ResourceCode.Secrets]: 'secrets',
    [ResourceCode.Files]: 'files',
};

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
    ],
})
export class PermissionsTableComponent {
    catalog = input.required<CatalogResponse>();
    /** Groups shown after the catalog's groups, with rows extensions add (see `ROLE_PERMISSION_EXTENSIONS`). Their
     *  columns are the catalog's actions; a row shows a cell only for its own actions. */
    extensionGroups = input<readonly PermissionMatrixGroup[]>([]);
    selectedPermissions = input.required<ReadonlySet<string>>();
    readonly = input(false);
    /** Set of `${resource}:${action}` keys the actor is NOT allowed to grant (ceiling rule).
     *  Ignored in readonly mode (all cells are already non-interactive). */
    disabledPermissions = input<ReadonlySet<string>>(new Set<string>());
    /** By cell key (`<code>:<action>`), for types with per-item rules: whether every item has the action, some or
     *  none. Such a cell shows this instead of the Default Actions tick; a cell without an entry shows the tick. */
    resourceActionStates = input<ReadonlyMap<string, ResourceActionState>>(new Map());
    /** "Apply Default Actions to new {items}" by resource type; a type left out reads as on. `null` hides the column
     *  (a built-in role, which behaves as on). */
    autoGrantNewEntities = input<ReadonlyMap<string, boolean> | null>(null);
    /** Greys the "new items" checkboxes: the admin may not change the setting (a built-in role). */
    autoGrantNewEntitiesDisabled = input(false);
    /** Why the backend refused a row's actions, by row code; shown under the row. */
    rowErrors = input<ReadonlyMap<string, string>>(new Map());
    /** What an expanded row shows (its rules on single items); without it no row has an expand control. */
    rowExpansion = input<TemplateRef<{ $implicit: PermissionMatrixRow }>>();

    /** `resourceType` is the row's code: a catalog resource code or an extension row's code. `select` is what the
     *  click asks for: a cell showing "all" or "some" items is unticked everywhere. */
    permissionToggle = output<{ resourceType: string; action: ActionCode; select: boolean }>();
    /** Toggles ALL applicable & grantable actions for a resource on/off. Like every header box (this one,
     *  `groupToggle`, `groupActionToggle`), `select: false` means "untick every cell it reaches, everywhere": the
     *  Default Actions tick and the action on every single item. */
    resourceToggle = output<{ resourceCode: string; select: boolean }>();
    /** Toggles ALL applicable & grantable actions across every resource in a group. */
    groupToggle = output<{ groupKey: string; select: boolean }>();
    /** Toggles a single action across every applicable & grantable resource in a group. */
    groupActionToggle = output<{ groupKey: string; actionCode: ActionCode; select: boolean }>();
    selectAllClick = output<void>();
    clearAllClick = output<void>();
    /** Adds the missing recommended keys triggered by a specific resource to the selection. */
    enableRecommendedForResource = output<{ resourceCode: string; keys: string[] }>();
    autoGrantToggle = output<{ resourceType: string; value: boolean }>();
    resourceExpandToggle = output<{ resourceCode: string; expanded: boolean }>();

    /** Not Tab stops: a row takes the focus when its recommendation banner, and the button that had it, goes. */
    private readonly resourceRows = viewChildren<ElementRef<HTMLElement>>('resourceRow');

    private readonly hostEl = inject<ElementRef<HTMLElement>>(ElementRef);

    searchTerm = signal('');
    collapsedGroups = signal<Set<string>>(new Set());
    /** Missing-keys signatures whose recommendation banner the user dismissed within this dialog
     *  session. Only hides the banner UI — yellow borders on recommended checkboxes remain visible. */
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

    /** Catalog rows follow the strict rule "every action requires View"; extension rows have their own `requires`. */
    private readonly catalogCodes = computed<ReadonlySet<string>>(
        () => new Set(this.catalog().resource_types.map((resourceType) => resourceType.code))
    );

    /** The row each cell key belongs to. Row codes may contain `:` themselves, so a key is never split to find it. */
    private readonly rowCodeByKey = computed<Map<string, string>>(() => {
        const map = new Map<string, string>();
        for (const row of this.allRows()) {
            for (const action of row.actions) map.set(permissionKey(row.code, action), row.code);
        }
        return map;
    });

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
        const rowCodeByKey = this.rowCodeByKey();
        const acc = new Map<string, { triggers: Set<string>; missing: Set<string> }>();
        for (const trigger of selected) {
            const deps = relations[trigger];
            if (!deps || deps.length === 0) continue;
            const resource = rowCodeByKey.get(trigger);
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

    /** Union of all missing recommended keys — drives yellow highlighting and the global pending count. */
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
            if (this.isBannerDismissed(resourceCode)) continue;
            result.push({ resourceCode, missingKeys: entry.missingKeys });
        }
        return result;
    });

    private readonly visibleRecommendationByResource = computed<Map<string, { missingKeys: string[] }>>(() => {
        const map = new Map<string, { missingKeys: string[] }>();
        for (const entry of this.consolidatedRecommendations()) map.set(entry.resourceCode, entry);
        return map;
    });

    recommendationFor(resourceCode: string): { missingKeys: string[] } | undefined {
        return this.visibleRecommendationByResource().get(resourceCode);
    }

    readonly globalPendingCount = computed(() => this.recommendedSet().size);

    private readonly orderedPendingResourceCodes = computed<string[]>(() => {
        const winners = this.consolidationWinners();
        const codes: string[] = [];
        for (const row of this.allRows()) {
            if (winners.has(row.code) && !this.isBannerDismissed(row.code)) codes.push(row.code);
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

    /** Whether the recommendation banner for this resource's missing-keys signature has been dismissed. */
    isBannerDismissed(resourceCode: string): boolean {
        const signature = this.missingKeysSignatureByResource().get(resourceCode);
        return signature !== undefined && this.dismissedSignatures().has(signature);
    }

    private readonly applicableKeySet = computed<Set<string>>(() => new Set(this.rowCodeByKey().keys()));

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

    isApplicable(row: PermissionMatrixRow, action: CatalogAction): boolean {
        return row.actions.includes(action.code);
    }

    isChecked(resourceCode: string, actionCode: ActionCode): boolean {
        return this.selectedPermissions().has(permissionKey(resourceCode, actionCode));
    }

    /** The cell's tooltip: what the action allows on that row, when the row says. */
    cellTooltip(row: PermissionMatrixRow, actionCode: ActionCode): string {
        return row.actionDescriptions[actionCode] ?? '';
    }

    /** The cell checkbox's name, `<row>: <action>`, with the description when the row has one (screen readers do not
     *  read the tooltip). */
    cellAriaLabel(row: PermissionMatrixRow, actionCode: ActionCode): string {
        const name = this.keyLabel(permissionKey(row.code, actionCode));
        const description = this.cellTooltip(row, actionCode);
        return description ? `${name}. ${description}` : name;
    }

    private hasGrantedPermission(row: PermissionMatrixRow): boolean {
        return row.actions.some((action) => this.isCellOn(row.code, action));
    }

    /** A cell's state: the type's per-item state when the caller gives one, else the Default Actions tick. Every
     *  box of the table (cell, row, group, column) counts through this. */
    private cellState(resourceCode: string, actionCode: ActionCode): ResourceActionState {
        const state = this.resourceActionStates().get(permissionKey(resourceCode, actionCode));
        return state ?? (this.isChecked(resourceCode, actionCode) ? 'all' : 'none');
    }

    /** On: ticked or "some" (a click on it unticks). */
    protected isCellOn(resourceCode: string, actionCode: ActionCode): boolean {
        return this.cellState(resourceCode, actionCode) !== 'none';
    }

    /** The box's tick: off for "some", which shows as "-". */
    protected isCellTicked(resourceCode: string, actionCode: ActionCode): boolean {
        return this.isCellOn(resourceCode, actionCode) && !this.isCellIndeterminate(resourceCode, actionCode);
    }

    protected isCellIndeterminate(resourceCode: string, actionCode: ActionCode): boolean {
        return this.cellState(resourceCode, actionCode) === 'some';
    }

    isCellDisabled(resourceCode: string, actionCode: ActionCode): boolean {
        return this.readonly() || this.disabledPermissions().has(permissionKey(resourceCode, actionCode));
    }

    isRecommended(resourceCode: string, actionCode: ActionCode): boolean {
        return this.recommendedSet().has(permissionKey(resourceCode, actionCode));
    }

    /** Tri-state for a single resource row. Considers only grantable actions. */
    resourceState(row: PermissionMatrixRow): TriState {
        return this.headerState(row.actions.map((action) => [row.code, action] as const));
    }

    /** Tri-state for a group header checkbox. Considers only grantable actions in the group. */
    groupState(group: PermissionMatrixGroup): TriState {
        return this.headerState(group.rows.flatMap((row) => row.actions.map((action) => [row.code, action] as const)));
    }

    /** Whether the row-checkbox should render as fully-checked (drives the `checked` input). */
    resourceCheckboxChecked(row: PermissionMatrixRow): boolean {
        return this.resourceState(row) === 'checked';
    }

    resourceCheckboxIndeterminate(row: PermissionMatrixRow): boolean {
        return this.resourceState(row) === 'indeterminate';
    }

    groupCheckboxChecked(group: PermissionMatrixGroup): boolean {
        return this.groupState(group) === 'checked';
    }

    groupCheckboxIndeterminate(group: PermissionMatrixGroup): boolean {
        return this.groupState(group) === 'indeterminate';
    }

    /** Tri-state for a single action across all resources of a group. Considers only applicable & grantable cells. */
    groupActionState(group: PermissionMatrixGroup, actionCode: ActionCode): TriState {
        return this.headerState(
            group.rows.filter((row) => row.actions.includes(actionCode)).map((row) => [row.code, actionCode] as const)
        );
    }

    groupActionCheckboxChecked(group: PermissionMatrixGroup, actionCode: ActionCode): boolean {
        return this.groupActionState(group, actionCode) === 'checked';
    }

    groupActionCheckboxIndeterminate(group: PermissionMatrixGroup, actionCode: ActionCode): boolean {
        return this.groupActionState(group, actionCode) === 'indeterminate';
    }

    /** Whether the group has at least one applicable & grantable cell for this action. */
    hasGroupApplicableAction(group: PermissionMatrixGroup, actionCode: ActionCode): boolean {
        const disabled = this.disabledPermissions();
        for (const row of group.rows) {
            if (!row.actions.includes(actionCode)) continue;
            if (!disabled.has(permissionKey(row.code, actionCode))) return true;
        }
        return false;
    }

    /** Bulk-action click: toggle the action across every applicable & grantable resource in the group. */
    onGroupActionToggleClick(group: PermissionMatrixGroup, actionCode: ActionCode, checkbox: CheckboxComponent): void {
        if (this.readonly()) return;
        const select = this.groupActionState(group, actionCode) === 'empty';
        checkbox.checked.set(select);
        const disabled = this.disabledPermissions();
        this.lastToggledResources.set(
            new Set(
                group.rows
                    .filter(
                        (row) => row.actions.includes(actionCode) && !disabled.has(permissionKey(row.code, actionCode))
                    )
                    .map((row) => row.code)
            )
        );
        if (select && actionCode !== ActionCode.Read) {
            for (const row of group.rows) {
                if (!row.actions.includes(actionCode) || disabled.has(permissionKey(row.code, actionCode))) continue;
                this.tickViewFirst(row);
            }
        }
        this.groupActionToggle.emit({ groupKey: group.key, actionCode, select });
        if (!select && actionCode === ActionCode.Read) {
            for (const row of group.rows) {
                if (!disabled.has(permissionKey(row.code, ActionCode.Read))) this.untickActionsBesideView(row);
            }
        }
    }

    /**
     * Row-checkbox click: an empty row selects everything grantable; a "-" or fully-checked row clears it.
     * Every tri-state handler here sets the box's own state: clicking a "-" box makes the browser tick it,
     * and when the click clears instead, `[checked]` stays false — an unchanged binding Angular won't rewrite.
     */
    onResourceRowToggle(row: PermissionMatrixRow, checkbox: CheckboxComponent): void {
        if (this.readonly()) return;
        const select = this.resourceState(row) === 'empty';
        checkbox.checked.set(select);
        this.lastToggledResources.set(new Set([row.code]));
        this.resourceToggle.emit({ resourceCode: row.code, select });
    }

    /** BULK SELECT row leading checkbox: toggle every applicable & grantable action in the group. */
    onGroupBulkToggle(group: PermissionMatrixGroup, checkbox: CheckboxComponent): void {
        if (this.readonly()) return;
        const select = this.groupState(group) === 'empty';
        checkbox.checked.set(select);
        this.lastToggledResources.set(new Set(group.rows.map((row) => row.code)));
        this.groupToggle.emit({ groupKey: group.key, select });
    }

    /** A cell click. On a catalog row every action requires View: ticking one ticks View first; unticking View
     *  unticks every other action of the row that is on, each as its own `permissionToggle`, so "untick everywhere"
     *  carries the rule to single items too. */
    onPermissionCellToggle(row: PermissionMatrixRow, action: ActionCode, checkbox: CheckboxComponent): void {
        const select = !this.isCellOn(row.code, action);
        checkbox.checked.set(select);
        this.lastToggledResources.set(new Set([row.code]));
        if (select && action !== ActionCode.Read) this.tickViewFirst(row);
        this.permissionToggle.emit({ resourceType: row.code, action, select });
        if (!select && action === ActionCode.Read) this.untickActionsBesideView(row);
    }

    protected onAutoGrantToggle(row: PermissionMatrixRow, value: boolean): void {
        this.autoGrantToggle.emit({ resourceType: row.code, value });
    }

    protected onResourceExpandToggle(row: PermissionMatrixRow): void {
        const expanded = !this.isExpanded(row.code);
        this.expandedResources.update((set) => {
            const next = new Set(set);
            if (expanded) next.add(row.code);
            else next.delete(row.code);
            return next;
        });
        this.resourceExpandToggle.emit({ resourceCode: row.code, expanded });
    }

    protected isExpanded(resourceCode: string): boolean {
        return this.expandedResources().has(resourceCode);
    }

    /** A missing value reads as on. */
    protected isAutoGrantOn(resourceCode: string): boolean {
        return this.autoGrantNewEntities()?.get(resourceCode) ?? true;
    }

    protected autoGrantLabel(row: PermissionMatrixRow): string {
        return `Apply Default Actions to new ${this.itemsNoun(row)}`;
    }

    /** What the setting does; the tooltip of the cell (read with the focus, as the tooltip describes its host). */
    protected autoGrantExplanation(row: PermissionMatrixRow): string {
        const items = this.itemsNoun(row);
        const capitalized = items.charAt(0).toUpperCase() + items.slice(1);
        return (
            `When off, this role doesn't see ${items} created by other roles. ` +
            `${capitalized} created by members of this role always get its Default Actions.`
        );
    }

    protected expandLabel(row: PermissionMatrixRow): string {
        return `${this.isExpanded(row.code) ? 'Hide' : 'Show'} rules for single ${this.itemsNoun(row)}`;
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

    onEnableResourceRecommended(resourceCode: string): void {
        const entry = this.recommendedByResource().get(resourceCode);
        if (!entry || entry.missingKeys.length === 0) return;
        this.enableRecommendedForResource.emit({ resourceCode, keys: entry.missingKeys });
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

    private focusResourceRow(resourceCode: string): void {
        this.resourceRows()
            .find((row) => row.nativeElement.dataset['resourceCode'] === resourceCode)
            ?.nativeElement.focus();
    }

    private scrollRequestId = 0;

    private scrollToResourceWhenSettled(resourceCode: string, deadline = performance.now() + 1000): void {
        const requestId = ++this.scrollRequestId;
        const host = this.hostEl.nativeElement;
        requestAnimationFrame(() => {
            if (requestId !== this.scrollRequestId) return;
            const el = host.querySelector<HTMLElement>(`[data-resource-code="${resourceCode}"]`);
            const container = host.querySelector<HTMLElement>('.perm-table');
            if (!el || !container) return;
            let lastTop = el.getBoundingClientRect().top;
            let stableFrames = 0;
            const step = (): void => {
                if (requestId !== this.scrollRequestId) return;
                const top = el.getBoundingClientRect().top;
                stableFrames = Math.abs(top - lastTop) < 0.5 ? stableFrames + 1 : 0;
                lastTop = top;
                if (stableFrames >= 3 || performance.now() >= deadline) {
                    this.scrollRowUnderStickyHeader(container, el);
                    return;
                }
                requestAnimationFrame(step);
            };
            requestAnimationFrame(step);
        });
    }

    private scrollRowUnderStickyHeader(container: HTMLElement, el: HTMLElement): void {
        const headers = container.querySelector<HTMLElement>('.perm-headers');
        const topBanner = container.querySelector<HTMLElement>('.related-banner.top');
        const stickyOffset =
            (headers?.getBoundingClientRect().height ?? 0) + (topBanner?.getBoundingClientRect().height ?? 0) + 8;
        const currentOffset =
            el.getBoundingClientRect().top - container.getBoundingClientRect().top + container.scrollTop;
        container.scrollTo({ top: Math.max(0, currentOffset - stickyOffset), behavior: 'smooth' });
    }

    private itemsNoun(row: PermissionMatrixRow): string {
        return ITEMS_NOUN[row.code] ?? row.label.toLowerCase();
    }

    private followsStrictView(row: PermissionMatrixRow): boolean {
        return this.catalogCodes().has(row.code) && row.actions.includes(ActionCode.Read);
    }

    /** Unticks, everywhere, every action of a catalog row that is on, except View, and except Create on files: a
     *  folder may hold Create without View (a drop box). */
    private untickActionsBesideView(row: PermissionMatrixRow): void {
        if (!this.followsStrictView(row)) return;
        for (const action of row.actions) {
            if (action === ActionCode.Read || !this.isCellOn(row.code, action)) continue;
            if (row.code === ResourceCode.Files && action === ActionCode.Create) continue;
            this.permissionToggle.emit({ resourceType: row.code, action, select: false });
        }
    }

    /** A header box over the cells, grantable ones only: "-" when any cell is "some" or the cells differ. */
    private headerState(cells: readonly (readonly [string, ActionCode])[]): TriState {
        const disabled = this.disabledPermissions();
        const states = cells
            .filter(([code, action]) => !disabled.has(permissionKey(code, action)))
            .map(([code, action]) => this.cellState(code, action));
        if (states.length === 0 || states.every((state) => state === 'none')) return 'empty';
        if (states.every((state) => state === 'all')) return 'checked';
        return 'indeterminate';
    }

    /** Ticks the row's View (its Default Actions) when an action is about to be ticked without it. */
    private tickViewFirst(row: PermissionMatrixRow): void {
        if (!this.followsStrictView(row) || this.isChecked(row.code, ActionCode.Read)) return;
        this.permissionToggle.emit({ resourceType: row.code, action: ActionCode.Read, select: true });
    }

    readonly gridTemplate = computed(() => {
        const actionColumns = `repeat(${this.catalog().actions.length}, 100px)`;
        const autoGrantColumn = this.autoGrantNewEntities() === null ? '' : ' 120px';
        return `24px minmax(280px, 1fr) ${actionColumns}${autoGrantColumn}`;
    });
}
