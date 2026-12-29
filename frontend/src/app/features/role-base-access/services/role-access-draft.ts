import { computed, Injectable, signal, untracked } from '@angular/core';
import {
    ActionCode,
    EntityKind,
    EntityPermissionChange,
    GiveActionsEverywhere,
    OwnRuleSummary,
    RemoveActionsEverywhere,
    RoleEntityPermissionRow,
    RoleFileEntityPermissionRow,
    RolePermission,
    UpdateRoleRequest,
} from '@shared/models';

export type TopState = 'all' | 'some' | 'none';

export interface RoleAccessRowView {
    actions: ReadonlySet<ActionCode>;
    /** The item's actions differ from the future permissions (a file or folder: from what it inherits). */
    isOwn: boolean;
    /** Files only: path of the folder the item inherits from; null when it follows the future permissions or is own. */
    inheritedFrom: string | null;
    /** Folders only. */
    itemsInsideDiffer: boolean;
    /** Actions the saver cannot turn on for this item (unticked and not in the row's `editable_actions`). */
    disabledActions: ReadonlySet<ActionCode>;
}

/** One resource type of the catalog, as the draft needs it. */
export interface RoleAccessDraftResource {
    /** Catalog resource type code, e.g. 'flows'. */
    code: string;
    /** The kinds of item of the type, e.g. ['flow']; tools: ['python_tool', 'mcp_tool']; no per-item rules: []. */
    kinds: readonly EntityKind[];
    /** Actions an item of this type can hold (catalog `entity_actions`). */
    entityActions: readonly ActionCode[];
}

type DraftRow = RoleEntityPermissionRow | RoleFileEntityPermissionRow;
/** The top state of every action, by resource type code. */
type TopStates = ReadonlyMap<string, ReadonlyMap<ActionCode, TopState>>;
type ActionSet = ReadonlySet<ActionCode>;
type DraftPayload = Pick<
    UpdateRoleRequest,
    | 'permissions'
    | 'keep_existing_item_actions'
    | 'entity_permission_changes'
    | 'give_actions_everywhere'
    | 'remove_actions_everywhere'
>;

/** What an item holds: its own actions, or what it inherits. The `actions` of an inheriting item stand in for its
 *  folder when that folder is not loaded. */
interface ItemState {
    inherits: boolean;
    actions: ActionSet;
}

/** One unsaved edit of single items, in the order it was made; a later one wins on the same item and action. */
type DraftOperation =
    | { type: 'item'; kind: EntityKind; entityId: number; state: ItemState; includeInside: boolean }
    | { type: 'resetAll'; kind: EntityKind }
    | { type: 'everywhere'; kind: EntityKind; actions: ActionSet; give: boolean };

/** A loaded item after the unsaved edits. */
interface DraftItem {
    row: DraftRow;
    holdable: ActionSet;
    state: ItemState;
    /** What the save leaves on the item when the item itself is not named in it. */
    baseline: ItemState;
    /** Edited one by one (or by "reset all"), so the save may have to name it. */
    named: boolean;
    /** Reset together with every rule inside it (a folder), whatever was done to the folder after. */
    includeInside: boolean;
    /** The rules inside the folder were reset. */
    rulesInsideReset: boolean;
}

/** A loaded item as every view shows it, and what the save names on it. */
interface ResolvedItem {
    item: DraftItem;
    view: RoleAccessRowView;
    /** What the item inherits now; null for a file or folder whose folder is not loaded. */
    inherited: ActionSet | null;
    change: EntityPermissionChange | null;
}

/** Whether the items of one kind hold an action: at least one, and every one. */
interface Holding {
    some: boolean;
    every: boolean;
}

const NO_ACTIONS: ActionSet = new Set();
/** A kind whose summary is not in yet: some of its items may hold the action, some may not. */
const UNKNOWN_HOLDING: Holding = { some: true, every: false };
const ACTION_ORDER: readonly ActionCode[] = Object.values(ActionCode);
const UNLOADED_ROW_VIEW: RoleAccessRowView = {
    actions: NO_ACTIONS,
    isOwn: false,
    inheritedFrom: null,
    itemsInsideDiffer: false,
    disabledActions: NO_ACTIONS,
};

/**
 * The role editor's one state owner: the saved future permissions, every row any view loaded and every unsaved change,
 * turned into what each row, future permissions row and top row shows and into what the save sends. Provided by
 * the role dialog; every read is signal-backed.
 */
@Injectable()
export class RoleAccessDraft {
    private readonly resources = signal<ReadonlyMap<string, RoleAccessDraftResource>>(new Map());
    /** The future permissions of every resource type, as saved and after the unsaved edits. */
    private readonly saved = signal<ReadonlyMap<string, ActionSet>>(new Map());
    private readonly current = signal<ReadonlyMap<string, ActionSet>>(new Map());
    private readonly summaries = signal<ReadonlyMap<EntityKind, OwnRuleSummary>>(new Map());
    private readonly rows = signal<ReadonlyMap<EntityKind, ReadonlyMap<number, DraftRow>>>(new Map());
    private readonly operations = signal<readonly DraftOperation[]>([]);
    /** While the items of another role or organization load, the top states as shown before they were reset; null when
     *  the top states come from the items as loaded. */
    private readonly heldTopStates = signal<TopStates | null>(null);

    private readonly resourceOfKind = computed(
        () =>
            new Map(
                Array.from(this.resources().values()).flatMap((resource) =>
                    resource.kinds.map((kind) => [kind, resource] as const)
                )
            )
    );
    private readonly items = computed(() => this.foldOperations());
    private readonly resolved = computed(() => {
        const resolved = new Map<EntityKind, ReadonlyMap<number, ResolvedItem>>();
        for (const [kind, items] of this.items()) {
            const resource = this.resourceOfKind().get(kind);
            if (resource) resolved.set(kind, new KindResolution(kind, items, this.defaultActions(resource.code)).all());
        }
        return resolved;
    });
    /** The top clicks, per kind and action: true gives the action to every item, false takes it off every one. */
    private readonly everywhere = computed(() => {
        const everywhere = new Map<EntityKind, Map<ActionCode, boolean>>();
        for (const operation of this.operations()) {
            if (operation.type !== 'everywhere') continue;
            const byAction = everywhere.get(operation.kind) ?? new Map<ActionCode, boolean>();
            for (const action of operation.actions) byAction.set(action, operation.give);
            everywhere.set(operation.kind, byAction);
        }
        return everywhere;
    });
    private readonly entityChanges = computed(() =>
        Array.from(this.resolved().values()).flatMap((items) =>
            Array.from(items.values()).flatMap((resolved) => (resolved.change ? [resolved.change] : []))
        )
    );
    private readonly defaultActionsChanged = computed(() => !sameDefaultActions(this.saved(), this.current()));
    /** The top state of every action of every resource type, computed once per change of the draft. */
    private readonly topStates = computed(() => {
        const states = new Map<string, ReadonlyMap<ActionCode, TopState>>();
        for (const resource of this.resources().values()) {
            const kinds = resource.kinds.map((kind) => ({
                holdable: kindHoldable(resource, kind),
                holdings: this.holdingsOf(kind, resource.code),
            }));
            const defaults = this.defaultActions(resource.code);
            states.set(
                resource.code,
                new Map(
                    ACTION_ORDER.map((action) => [
                        action,
                        topStateOf(
                            defaults.has(action),
                            kinds
                                .filter((kind) => kind.holdable.has(action))
                                .map((kind) => kind.holdings.get(action) ?? UNKNOWN_HOLDING)
                        ),
                    ])
                )
            );
        }
        return states;
    });
    /** The top states shown when the items were last reset, for `holdTopStates`. */
    private topStatesAtReset: TopStates | null = null;

    /** Start from the saved state; drops every unsaved change and every loaded row. */
    load(resources: readonly RoleAccessDraftResource[], saved: readonly RolePermission[]): void {
        this.recordTopStatesAtReset();
        const savedState = new Map(saved.map((entry) => [entry.resource_type, new Set(entry.actions)]));
        this.resources.set(new Map(resources.map((resource) => [resource.code, resource])));
        this.saved.set(savedState);
        this.current.set(savedState);
        this.dropItems();
    }

    /** Drops every loaded row and summary and every unsaved change of single items (top clicks included), keeping the
     *  future permissions as edited: the items of another organization are loaded next. */
    clearItems(): void {
        this.recordTopStatesAtReset();
        this.dropItems();
    }

    /** Called by `RoleAccessRowsLoader` when it starts loading the items after `load` or `clearItems`: until
     *  `releaseTopStates`, the top cells keep what they showed before the reset, so no cell shows the "some" of a kind
     *  not loaded yet. Nothing is held when nothing was shown before (the first load). */
    holdTopStates(): void {
        const shown = this.topStatesAtReset;
        this.topStatesAtReset = null;
        if (shown && shown.size > 0) this.heldTopStates.set(shown);
    }

    /** Called by `RoleAccessRowsLoader` once the items it started loading are in: the top cells show them (a kind that
     *  failed to load: "some"). */
    releaseTopStates(): void {
        this.heldTopStates.set(null);
    }

    /** Called by `RoleAccessRowsLoader`, the one code that loads rows and summaries; until a kind has a summary its
     *  items are not known and its top cells show "some". Rows are keyed by kind and `entity_id`. */
    setOwnRuleSummary(kind: EntityKind, summary: OwnRuleSummary): void {
        this.summaries.update((summaries) => new Map(summaries).set(kind, summary));
    }

    addRows(kind: EntityKind, rows: readonly (RoleEntityPermissionRow | RoleFileEntityPermissionRow)[]): void {
        this.rows.update((byKind) => {
            const kindRows = new Map(byKind.get(kind));
            for (const row of rows) kindRows.set(row.entity_id, row);
            return new Map(byKind).set(kind, kindRows);
        });
    }

    /** Every item of the kind: the rows not in it leave the draft, except an item with an unsaved edit of its own, which
     *  keeps its row so the edit is still sent (the save refuses it when the item is gone). */
    replaceRows(kind: EntityKind, rows: readonly (RoleEntityPermissionRow | RoleFileEntityPermissionRow)[]): void {
        const edited = new Set(
            this.operations().flatMap((operation) =>
                operation.type === 'item' && operation.kind === kind ? [operation.entityId] : []
            )
        );
        this.rows.update((byKind) => {
            const kindRows = new Map([...(byKind.get(kind) ?? [])].filter(([entityId]) => edited.has(entityId)));
            for (const row of rows) kindRows.set(row.entity_id, row);
            return new Map(byKind).set(kind, kindRows);
        });
    }

    defaultActions(resourceCode: string): ReadonlySet<ActionCode> {
        return this.current().get(resourceCode) ?? NO_ACTIONS;
    }

    rowView(kind: EntityKind, entityId: number): RoleAccessRowView {
        return this.resolved().get(kind)?.get(entityId)?.view ?? UNLOADED_ROW_VIEW;
    }

    /** The name of a loaded item; null when no view loaded it. */
    itemName(kind: EntityKind, entityId: number): string | null {
        return this.rows().get(kind)?.get(entityId)?.name ?? null;
    }

    /**
     * `all` when the future permissions hold the action and every item that can hold it does; `none` when neither the
     * future permissions nor any item does; else `some`, also while the items of a kind are not known yet. An action no
     * item of the type can hold: the future permissions alone.
     */
    topState(resourceCode: string, action: ActionCode): TopState {
        const held = this.heldTopStates();
        if (held) return held.get(resourceCode)?.get(action) ?? 'none';
        return (
            this.topStates().get(resourceCode)?.get(action) ??
            topStateOf(this.defaultActions(resourceCode).has(action), [])
        );
    }

    /** Whether an item of the kind has its own rule after the unsaved edits: a loaded item shown "Own", or an own
     *  rule not loaded yet (the summary's count, unless "reset all" reset every one). */
    hasOwnRules(kind: EntityKind): boolean {
        const loaded = Array.from(this.resolved().get(kind)?.values() ?? []);
        if (loaded.some(({ view }) => view.isOwn)) return true;
        if (this.wasResetAll(kind)) return false;
        const loadedRules = loaded.filter(({ item }) => item.row.source === 'own').length;
        return (this.summaries().get(kind)?.rules ?? 0) > loadedRules;
    }

    toggleItem(kind: EntityKind, entityId: number, action: ActionCode, on: boolean): void {
        const resolved = this.resolved().get(kind)?.get(entityId);
        if (!resolved) return;
        const { item, view, inherited } = resolved;
        const actions = intersect(withAction(view.actions, action, on, isFolder(item.row)), item.holdable);
        // A file or folder inside a folder that holds what it inherits follows that folder again.
        const inherits = isNested(item.row) && inherited !== null && sameActions(actions, inherited);
        this.addOperations({ type: 'item', kind, entityId, state: { inherits, actions }, includeInside: false });
    }

    resetItem(kind: EntityKind, entityId: number, includeInside = false): void {
        const item = this.items().get(kind)?.get(entityId);
        if (!item) return;
        this.addOperations({
            type: 'item',
            kind,
            entityId,
            state: { inherits: true, actions: item.state.actions },
            includeInside: includeInside && isFolder(item.row),
        });
    }

    resetAll(kind: EntityKind): void {
        this.addOperations({ type: 'resetAll', kind });
    }

    toggleDefault(resourceCode: string, action: ActionCode, on: boolean): void {
        this.setDefaultActions(resourceCode, withAction(this.defaultActions(resourceCode), action, on, false));
    }

    /** 'none' or 'some' gives the action to the future permissions and every item; 'all' removes it from both. */
    toggleTop(resourceCode: string, action: ActionCode): void {
        this.setTop(resourceCode, action, this.topState(resourceCode, action) !== 'all');
    }

    /** Gives the action to the future permissions and every item of the type, or takes it off both (a header box that
     *  clears a "some" cell); nothing when the top cell already shows that, so the save names only real changes. */
    setTop(resourceCode: string, action: ActionCode, give: boolean): void {
        if (this.topState(resourceCode, action) === (give ? 'all' : 'none')) return;
        this.toggleDefault(resourceCode, action, give);
        const resource = this.resources().get(resourceCode);
        if (!resource) return;
        const operations = resource.kinds.flatMap((kind): DraftOperation[] => {
            const actions = everywhereActions(kindHoldable(resource, kind), action, give);
            return actions ? [{ type: 'everywhere', kind, actions, give }] : [];
        });
        this.addOperations(...operations);
    }

    /** Only what differs from saved. A future permissions change is for new items only: existing items keep their
     *  permissions (a top click reaches them through the "everywhere" keys). */
    payload(): DraftPayload {
        const given = this.everywherePayload(true);
        const removed = this.everywherePayload(false);
        const changes = this.entityChanges();
        return {
            ...(this.defaultActionsChanged()
                ? { permissions: this.permissionsPayload(), keep_existing_item_actions: true }
                : {}),
            ...(changes.length > 0 ? { entity_permission_changes: changes } : {}),
            ...(given.length > 0 ? { give_actions_everywhere: given } : {}),
            ...(removed.length > 0 ? { remove_actions_everywhere: removed } : {}),
        };
    }

    /** What the top cells show now, held or from the items: a reset during a load keeps the state shown before it. */
    private recordTopStatesAtReset(): void {
        this.topStatesAtReset = untracked(() => this.heldTopStates() ?? this.topStates());
    }

    private dropItems(): void {
        this.summaries.set(new Map());
        this.rows.set(new Map());
        this.operations.set([]);
    }

    private addOperations(...operations: DraftOperation[]): void {
        if (operations.length > 0) this.operations.update((existing) => [...existing, ...operations]);
    }

    private setDefaultActions(resourceCode: string, actions: ActionSet): void {
        this.current.update((state) => new Map(state).set(resourceCode, actions));
    }

    /** Every loaded item with the unsaved edits applied in the order they were made. */
    private foldOperations(): ReadonlyMap<EntityKind, ReadonlyMap<number, DraftItem>> {
        const items = new Map<EntityKind, Map<number, DraftItem>>();
        for (const [kind, rows] of this.rows()) {
            const resource = this.resourceOfKind().get(kind);
            if (!resource) continue;
            const kindItems = new Map<number, DraftItem>();
            for (const [entityId, row] of rows)
                kindItems.set(entityId, startingItem(row, itemHoldable(resource, kind, row)));
            items.set(kind, kindItems);
        }
        for (const operation of this.operations()) {
            const kindItems = items.get(operation.kind);
            if (kindItems) applyOperation(kindItems, operation);
        }
        return items;
    }

    /**
     * Per action the items of the kind can hold, whether they hold it: the loaded ones as shown, the own rules not
     * loaded from the summary, and the items without a rule (they keep the saved future permissions), each with the top
     * clicks applied. While the kind's summary is not in, its items are not known (no action is in the map), except
     * an action a top click gave to every one or took off every one.
     */
    private holdingsOf(kind: EntityKind, resourceCode: string): ReadonlyMap<ActionCode, Holding> {
        const holdings = new Map<ActionCode, Holding>();
        const resource = this.resources().get(resourceCode);
        if (!resource) return holdings;
        const summary = this.summaries().get(kind);
        if (!summary) {
            // No summary means no loaded row either: the loader stores both from the same response.
            for (const [action, given] of this.everywhere().get(kind) ?? []) {
                holdings.set(action, { some: given, every: true });
            }
            return holdings;
        }
        const loaded = Array.from(this.resolved().get(kind)?.values() ?? []);
        const wasResetAll = this.wasResetAll(kind);
        for (const action of kindHoldable(resource, kind)) {
            const holding: Holding = { some: false, every: true };
            const note = (some: boolean, every: boolean): void => {
                holding.some ||= some;
                holding.every &&= every;
            };
            for (const { item, view } of loaded) {
                if (item.holdable.has(action)) note(view.actions.has(action), view.actions.has(action));
            }
            holdings.set(action, holding);
            // After "reset all" every item of the kind is loaded and reset.
            if (wasResetAll) continue;

            // Own rules not loaded: the summary's counts minus the loaded rules, as saved; only items that can hold
            // the action are in either count. A top click moves every one of them to one side.
            // ponytail: rules inside a folder reset with "and N rules inside" that are not loaded stay counted until
            // the save; the state is exact after it (the summary is reloaded).
            const loadedRules = loaded.filter(({ item }) => item.row.source === 'own' && item.holdable.has(action));
            const loadedWith = loadedRules.filter(({ item }) => item.row.actions.includes(action)).length;
            let unloadedWith = (summary.rules_with_action[action] ?? 0) - loadedWith;
            let unloadedWithout = (summary.rules_without_action[action] ?? 0) - (loadedRules.length - loadedWith);
            const given = this.everywhere().get(kind)?.get(action);
            if (given !== undefined) {
                [unloadedWith, unloadedWithout] = given
                    ? [unloadedWith + unloadedWithout, 0]
                    : [0, unloadedWith + unloadedWithout];
            }
            note(unloadedWith > 0, unloadedWithout <= 0);
            if (summary.has_items_without_rule) {
                // ponytail: the items without a rule are one group holding the saved future permissions (and the top
                // clicks), even where every one of them is loaded or cannot hold the action; exact after the save.
                const holds = given ?? this.saved().get(resourceCode)?.has(action) ?? false;
                note(holds, holds);
            }
        }
        return holdings;
    }

    private wasResetAll(kind: EntityKind): boolean {
        return this.operations().some((operation) => operation.type === 'resetAll' && operation.kind === kind);
    }

    private permissionsPayload(): RolePermission[] {
        return Array.from(this.current(), ([code, actions]) => ({
            resource_type: code,
            actions: orderedActions(actions),
        }));
    }

    private everywherePayload(give: boolean): (GiveActionsEverywhere & RemoveActionsEverywhere)[] {
        return Array.from(this.everywhere()).flatMap(([kind, byAction]) => {
            const actions = new Set(
                Array.from(byAction).flatMap(([action, given]) => (given === give ? [action] : []))
            );
            return actions.size > 0 ? [{ entity_kind: kind, actions: orderedActions(actions) }] : [];
        });
    }
}

/**
 * What each loaded item of one kind shows, given the current future permissions: an inheriting file or folder holds
 * what its nearest loaded folder holds, every other item holds its own actions.
 */
class KindResolution {
    private readonly byPath = new Map<string, DraftItem>();
    private readonly actionsMemo = new Map<DraftItem, ActionSet>();

    constructor(
        private readonly kind: EntityKind,
        private readonly items: ReadonlyMap<number, DraftItem>,
        private readonly defaults: ActionSet
    ) {
        for (const item of items.values()) {
            const path = pathOf(item.row);
            if (path !== null) this.byPath.set(path, item);
        }
    }

    all(): ReadonlyMap<number, ResolvedItem> {
        const ownInside = new Set<DraftItem>();
        const loadedRulesInside = new Map<DraftItem, number>();
        for (const item of this.items.values()) {
            const own = this.isOwn(item);
            for (const folder of this.ancestorsOf(item)) {
                if (own) ownInside.add(folder);
                if (item.row.source === 'own') loadedRulesInside.set(folder, (loadedRulesInside.get(folder) ?? 0) + 1);
            }
        }
        const resolved = new Map<number, ResolvedItem>();
        for (const [entityId, item] of this.items) {
            const actions = this.actionsOf(item);
            const row = item.row;
            // Rules inside that are not loaded keep the saved answer until they are reset.
            const unloadedRulesDiffer =
                'items_inside_differ' in row &&
                row.items_inside_differ &&
                !item.rulesInsideReset &&
                (loadedRulesInside.get(item) ?? 0) < row.own_rules_inside;
            resolved.set(entityId, {
                item,
                inherited: this.inheritedOf(item),
                change: this.changeOf(item),
                view: {
                    actions,
                    isOwn: this.isOwn(item),
                    inheritedFrom: this.inheritedFrom(item),
                    itemsInsideDiffer: isFolder(row) && (ownInside.has(item) || unloadedRulesDiffer),
                    disabledActions: new Set(
                        [...item.holdable].filter(
                            (action) => !actions.has(action) && !row.editable_actions.includes(action)
                        )
                    ),
                },
            });
        }
        return resolved;
    }

    private actionsOf(item: DraftItem): ActionSet {
        let actions = this.actionsMemo.get(item);
        if (!actions) {
            actions = this.resolve(item, item.state);
            this.actionsMemo.set(item, actions);
        }
        return actions;
    }

    private resolve(item: DraftItem, state: ItemState): ActionSet {
        return state.inherits ? (this.inheritedOf(item) ?? state.actions) : state.actions;
    }

    /** The nearest loaded folder's actions; the future permissions at the top level and on a flat type. */
    private inheritedOf(item: DraftItem): ActionSet | null {
        const [folder] = this.ancestorsOf(item);
        if (folder) return intersect(this.actionsOf(folder), item.holdable);
        return isNested(item.row) ? null : intersect(this.defaults, item.holdable);
    }

    private isOwn(item: DraftItem): boolean {
        if (item.state.inherits) return false;
        const inherited = this.inheritedOf(item) ?? intersect(this.defaults, item.holdable);
        return !sameActions(this.actionsOf(item), inherited);
    }

    private inheritedFrom(item: DraftItem): string | null {
        const row = item.row;
        if (!('inherited_from' in row) || this.isOwn(item)) return null;
        const folders = this.ancestorsOf(item);
        if (folders.length > 0) {
            const ownFolder = folders.find((folder) => this.isOwn(folder));
            return ownFolder ? pathOf(ownFolder.row) : null;
        }
        return item.state.inherits ? row.inherited_from : null;
    }

    /** A named item is sent when the save would leave it otherwise; a reset inside a reset folder goes with it. A
     *  folder reset with the rules inside is always sent: the rules inside are reset, then the folder gets its actions
     *  (`null`: what it inherits). */
    private changeOf(item: DraftItem): EntityPermissionChange | null {
        if (!item.named) return null;
        const target = { entity_kind: this.kind, entity_id: item.row.entity_id };
        const actions = item.state.inherits ? null : orderedActions(item.state.actions);
        if (item.includeInside) return { ...target, actions, include_inside: true };
        // Inside a folder reset with its rules inside the save resets the item too: it is named with its own actions
        // whenever it does not follow the folder, whatever it held before.
        const coveredByFolder = this.ancestorsOf(item).some((folder) => folder.includeInside);
        if (coveredByFolder) return item.state.inherits ? null : { ...target, actions };
        if (sameActions(this.actionsOf(item), this.resolve(item, item.baseline))) return null;
        return { ...target, actions };
    }

    /** The loaded folders above a file or folder, nearest first. */
    private ancestorsOf(item: DraftItem): DraftItem[] {
        const path = pathOf(item.row) ?? '';
        const folders: DraftItem[] = [];
        for (let end = path.lastIndexOf('/'); end > 0; end = path.lastIndexOf('/', end - 1)) {
            const folder = this.byPath.get(path.slice(0, end));
            if (folder) folders.push(folder);
        }
        return folders;
    }
}

/** A loaded row before any edit. A file or folder inside a folder without its own rule follows that folder; every
 *  other item keeps its actions by value (a top-level item keeps them when the future permissions change). */
function startingItem(row: DraftRow, holdable: ActionSet): DraftItem {
    const state: ItemState = {
        inherits: row.source !== 'own' && isNested(row),
        actions: intersect(new Set(row.actions), holdable),
    };
    return { row, holdable, state, baseline: state, named: false, includeInside: false, rulesInsideReset: false };
}

function applyOperation(items: ReadonlyMap<number, DraftItem>, operation: DraftOperation): void {
    switch (operation.type) {
        case 'item': {
            const item = items.get(operation.entityId);
            if (!item) return;
            item.state = operation.state;
            item.named = true;
            // A later edit of a folder whose rules inside were reset keeps that reset: it happened.
            if (!operation.includeInside) return;
            item.includeInside = true;
            item.rulesInsideReset = true;
            for (const inside of itemsInside(items, item.row)) {
                markReset(inside);
                inside.rulesInsideReset = true;
            }
            return;
        }
        case 'resetAll':
            for (const item of items.values()) {
                markReset(item);
                item.includeInside = false;
                item.rulesInsideReset = true;
            }
            return;
        case 'everywhere':
            for (const item of items.values()) {
                item.state = afterEverywhere(item.state, operation.actions, operation.give, item.holdable);
                item.baseline = afterEverywhere(item.baseline, operation.actions, operation.give, item.holdable);
            }
    }
}

function markReset(item: DraftItem): void {
    item.state = { inherits: true, actions: item.state.actions };
    item.named = true;
}

function itemsInside(items: ReadonlyMap<number, DraftItem>, folder: DraftRow): DraftItem[] {
    const prefix = `${pathOf(folder)}/`;
    return Array.from(items.values()).filter((item) => pathOf(item.row)?.startsWith(prefix));
}

/** An item after a top click: what it can hold of the given actions is added, the removed actions are taken off. */
function afterEverywhere(state: ItemState, actions: ActionSet, give: boolean, holdable: ActionSet): ItemState {
    const next = give
        ? new Set([...state.actions, ...[...actions].filter((action) => holdable.has(action))])
        : new Set([...state.actions].filter((action) => !actions.has(action)));
    return { inherits: state.inherits, actions: next };
}

/**
 * What a top click sends for one kind, or null when its items cannot hold the action. A given action goes with View;
 * removing View removes every action, except Create (a folder keeps it, a drop box).
 */
function everywhereActions(holdable: ActionSet, action: ActionCode, give: boolean): ActionSet | null {
    if (!holdable.has(action)) return null;
    if (give) return new Set([action, ActionCode.Read]);
    if (action !== ActionCode.Read) return new Set([action]);
    return new Set([...holdable].filter((held) => held !== ActionCode.Create));
}

/** Ticking any action ticks View too; unticking View unticks every action, except Create on a folder (a drop box). */
function withAction(actions: ActionSet, action: ActionCode, on: boolean, keepsDropBox: boolean): ActionSet {
    if (on) return new Set([...actions, action, ActionCode.Read]);
    if (action !== ActionCode.Read) return new Set([...actions].filter((held) => held !== action));
    return keepsDropBox && actions.has(ActionCode.Create) ? new Set([ActionCode.Create]) : NO_ACTIONS;
}

function topStateOf(defaultHolds: boolean, holdings: readonly Holding[]): TopState {
    if (defaultHolds && holdings.every((holding) => holding.every)) return 'all';
    if (!defaultHolds && !holdings.some((holding) => holding.some)) return 'none';
    return 'some';
}

/** The actions items of the kind can hold: the type's item actions, and Create on files, which folders hold. */
function kindHoldable(resource: RoleAccessDraftResource, kind: EntityKind): ActionSet {
    return new Set(kind === 'file' ? [...resource.entityActions, ActionCode.Create] : resource.entityActions);
}

function itemHoldable(resource: RoleAccessDraftResource, kind: EntityKind, row: DraftRow): ActionSet {
    return isFolder(row) ? kindHoldable(resource, kind) : new Set(resource.entityActions);
}

/** The item's path without the trailing slash the backend gives a folder (`hr/` → `hr`), so a folder's path is the
 *  prefix of every item inside it. */
function pathOf(row: DraftRow): string | null {
    return 'path' in row ? row.path.replace(/\/$/, '') : null;
}

function isNested(row: DraftRow): boolean {
    return pathOf(row)?.includes('/') ?? false;
}

function isFolder(row: DraftRow): boolean {
    return 'item_type' in row && row.item_type === 'folder';
}

function intersect(actions: ActionSet, holdable: ActionSet): ActionSet {
    return new Set([...actions].filter((action) => holdable.has(action)));
}

function sameActions(first: ActionSet, second: ActionSet): boolean {
    return first.size === second.size && [...first].every((action) => second.has(action));
}

/** A resource type missing from one side holds no future permissions there. */
function sameDefaultActions(first: ReadonlyMap<string, ActionSet>, second: ReadonlyMap<string, ActionSet>): boolean {
    const codes = new Set([...first.keys(), ...second.keys()]);
    return [...codes].every((code) => sameActions(first.get(code) ?? NO_ACTIONS, second.get(code) ?? NO_ACTIONS));
}

function orderedActions(actions: ActionSet): ActionCode[] {
    return ACTION_ORDER.filter((action) => actions.has(action));
}
