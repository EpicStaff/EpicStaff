import { computed, DestroyRef, inject, Signal, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { compareLabels, getLabelColorOption, LABEL_COLOR_OPTIONS, LabelColor, LabelDto } from '@shared/models';
import { BaseLabelsStore } from '@shared/services';
import { extractServerMessage } from '@shared/utils';
import { from, Observable, of, ReplaySubject, Subject } from 'rxjs';
import {
    catchError,
    concatMap,
    debounceTime,
    finalize,
    map,
    mergeMap,
    shareReplay,
    tap,
    toArray,
} from 'rxjs/operators';

import { ToastService } from '../../../services/notifications';

/** A label on all of the items being edited, on some of them, or on none. */
export type LabelCheckState = 'all' | 'some' | 'none';

/** The label filter's "Unlabeled" entry. */
export const UNLABELED_FILTER_VALUE = 'unlabeled';

/** Separates a label from its parent in a label's path. */
export const LABEL_PATH_SEPARATOR = ' / ';

export interface LabelledItem {
    readonly key: string;
    readonly labelIds: readonly number[];
    /** Built-in labels on the item: shown, ticked and filtered by, never edited or saved. */
    readonly builtInLabelIds?: readonly number[];
}

/** What a scope needs from the items its labels go on (tools, agents or shared surfaces). */
export interface LabelScopeItems {
    /** Every item with its label ids as shown (local changes included). */
    readonly items: Signal<readonly LabelledItem[]>;
    /** Shows new label lists at once, by item key, before they are saved. */
    setLocal(labels: ReadonlyMap<string, number[]>): void;
    /** Saves an item's whole label list (the server replaces the list it holds). */
    save(key: string, labelIds: number[]): Observable<unknown>;
    readonly noun: { readonly one: string; readonly many: string };
}

/** A label as the label UI shows it. */
export interface LabelRow {
    readonly id: number;
    readonly name: string;
    /** "Parent / Child" for a child label. */
    readonly path: string;
    readonly parentId: number | null;
    readonly depth: number;
    readonly hasChildren: boolean;
    /** Ships with the product: no edit, delete or child label, and never attached by hand. */
    readonly builtIn: boolean;
    /** The server's path, "Parent/Child". */
    readonly fullPath: string;
    readonly color: LabelColor;
    /** The label colour's text (and dot) and its tinted chip background. */
    readonly textColor: string;
    readonly tintColor: string;
}

/** Quiet time after the last label change before the changed items are saved. */
const SAVE_DEBOUNCE_MS = 300;
/** Saves sent at once when one change touches many items. */
const SAVE_CONCURRENCY = 6;

/** Colours a new label cycles through, in the palette's order; Default grey is left out. */
const NEW_LABEL_COLORS = LABEL_COLOR_OPTIONS.filter((option) => option.id !== LabelColor.Default).map(
    (option) => option.id
);

function plural(count: number, noun: { one: string; many: string }): string {
    return `${count} ${count === 1 ? noun.one : noun.many}`;
}

/**
 * One label tree (tool, agent or shared-surface labels) and the items it labels: the label rows, the explorer
 * filter, and optimistic label edits. Label creates, renames and deletes show at once (a new label under a temporary
 * negative id until the server answers); item label changes show at once and are saved a moment after the last one,
 * one request per changed item, a few at a time. Built in an injection context by the store owning the items.
 */
export class LabelScope {
    /**
     * Ticked filter values: label ids as strings, or `UNLABELED_FILTER_VALUE` alone (see `toggleFilter`). An item
     * passes when it has every ticked label, each one by itself or one of its child labels, or has no labels while
     * Unlabeled is ticked; nothing ticked lets all pass.
     */
    readonly filter = signal<string[]>([]);
    /** "Labels…" from a menu: the items it edits and the element it opens at; null while closed. */
    readonly picker = signal<{ keys: string[]; anchor: HTMLElement } | null>(null);

    /** Labels created here and not yet confirmed, under temporary negative ids. */
    private readonly pendingLabels = signal<LabelDto[]>([]);
    /** Label names and colours sent and not yet confirmed. */
    private readonly labelEdits = signal<ReadonlyMap<number, { name: string; color: LabelColor }>>(new Map());
    /** Labels being deleted (with their child labels): hidden until the server answers. */
    private readonly hiddenLabelIds = signal<ReadonlySet<number>>(new Set());

    private readonly labelsById = computed<ReadonlyMap<number, LabelDto>>(() => {
        const edits = this.labelEdits();
        const hidden = this.hiddenLabelIds();
        const result = new Map<number, LabelDto>();
        for (const label of [...this.storage.labels(), ...this.pendingLabels()]) {
            if (hidden.has(label.id)) continue;
            const edit = edits.get(label.id);
            result.set(
                label.id,
                edit ? { ...label, name: edit.name, metadata: { ...label.metadata, color: edit.color } } : label
            );
        }
        return result;
    });

    /** Every label in tree order: siblings built-in first, then by name, each followed by its child labels. */
    readonly rows = computed<LabelRow[]>(() => {
        const labelsById = this.labelsById();
        const byParent = new Map<number | null, LabelDto[]>();
        for (const label of labelsById.values()) {
            // A label whose parent is gone (deleted meanwhile) shows at the top level.
            const parent = label.parent !== null && labelsById.has(label.parent) ? label.parent : null;
            const siblings = byParent.get(parent);
            if (siblings) siblings.push(label);
            else byParent.set(parent, [label]);
        }
        const rows: LabelRow[] = [];
        const visited = new Set<number>();
        const visit = (parentId: number | null, parentPath: string, depth: number): void => {
            const children = (byParent.get(parentId) ?? []).sort(compareLabels);
            for (const label of children) {
                if (visited.has(label.id)) continue;
                visited.add(label.id);
                const path = parentPath ? parentPath + LABEL_PATH_SEPARATOR + label.name : label.name;
                const color = label.metadata?.color ?? LabelColor.Default;
                const option = getLabelColorOption(color);
                rows.push({
                    id: label.id,
                    name: label.name,
                    path,
                    parentId,
                    depth,
                    hasChildren: (byParent.get(label.id)?.length ?? 0) > 0,
                    builtIn: label.built_in === true,
                    fullPath: label.full_path,
                    color,
                    textColor: option.chipColor,
                    tintColor: option.chipBg,
                });
                visit(label.id, path, depth + 1);
            }
        };
        visit(null, '', 0);
        return rows;
    });

    readonly rowsById = computed<ReadonlyMap<number, LabelRow>>(() => new Map(this.rows().map((row) => [row.id, row])));

    /** Each label's id followed by its descendants' ids. */
    private readonly descendants = computed<ReadonlyMap<number, readonly number[]>>(() => {
        const rows = this.rows();
        const result = new Map<number, number[]>();
        // Tree order: a label's descendants are the rows right after it that are deeper than it.
        rows.forEach((row, index) => {
            const ids = [row.id];
            for (let next = index + 1; next < rows.length && rows[next].depth > row.depth; next++) {
                ids.push(rows[next].id);
            }
            result.set(row.id, ids);
        });
        return result;
    });

    readonly itemsByKey = computed<ReadonlyMap<string, LabelledItem>>(
        () => new Map(this.items.items().map((item) => [item.key, item]))
    );

    /** The filter as a test on an item's label ids (built-in ones included): every ticked value must hold. */
    readonly matches = computed<(labelIds: readonly number[]) => boolean>(() => {
        const ticked = this.filter();
        if (ticked.length === 0) return () => true;
        const rowsById = this.rowsById();
        const descendants = this.descendants();
        const unlabeledTicked = ticked.includes(UNLABELED_FILTER_VALUE);
        // Each ticked label, as the set of ids that satisfy it: the label and its child labels.
        const required = ticked
            .filter((value) => value !== UNLABELED_FILTER_VALUE)
            .map((value) => new Set(descendants.get(Number(value)) ?? []));
        return (labelIds) => {
            const known = labelIds.filter((id) => rowsById.has(id));
            if (unlabeledTicked && known.length > 0) return false;
            return required.every((satisfying) => known.some((id) => satisfying.has(id)));
        };
    });

    /** The ticked labels, for an item created while the filter is on. Built-in labels are left out: no one can set them. */
    readonly filterLabelIds = computed<number[]>(() => {
        const rowsById = this.rowsById();
        return this.filter()
            .filter((value) => value !== UNLABELED_FILTER_VALUE)
            .map(Number)
            .filter((id) => id > 0 && !rowsById.get(id)?.builtIn);
    });

    private readonly toast = inject(ToastService);
    /** Each pending label's server id, once known (an error if its creation failed). */
    private readonly tempLabelIds = new Map<number, ReplaySubject<number>>();
    private nextTempLabelId = -1;
    /** Label lists not yet sent, by item key, and what each of those items had before its first unsent change. */
    private readonly unsent = new Map<string, number[]>();
    private readonly beforeUnsent = new Map<string, number[]>();
    /** Label lists on their way to the server, counted by item key (a next batch can start before one ends). */
    private readonly sending = new Map<string, number>();
    private readonly save$ = new Subject<void>();

    constructor(
        private readonly storage: BaseLabelsStore,
        private readonly items: LabelScopeItems
    ) {
        this.save$
            .pipe(
                // Before the debounce: leaving the page sends what is still waiting for its quiet time.
                takeUntilDestroyed(inject(DestroyRef)),
                debounceTime(SAVE_DEBOUNCE_MS),
                concatMap(() => this.sendUnsent())
            )
            .subscribe();
    }

    /** Loads the labels; `force` asks the server again even when they are loaded. */
    load(force = false): void {
        this.storage.loadLabels(force).subscribe();
    }

    /** Ticks or unticks a filter value. Unlabeled excludes the labels: ticking it clears them, ticking a label clears it. */
    toggleFilter(value: string): void {
        this.filter.update((values) => {
            if (values.includes(value)) return values.filter((item) => item !== value);
            if (value === UNLABELED_FILTER_VALUE) return [value];
            return [...values.filter((item) => item !== UNLABELED_FILTER_VALUE), value];
        });
    }

    openPicker(keys: string[], anchor: HTMLElement): void {
        if (keys.length > 0) this.picker.set({ keys, anchor });
    }

    closePicker(): void {
        this.picker.set(null);
    }

    /** The colour a new label gets unless one is picked: the next one of the palette (grey left out). */
    nextColor(): LabelColor {
        return NEW_LABEL_COLORS[this.labelsById().size % NEW_LABEL_COLORS.length];
    }

    /**
     * Creates a label (under `parentId` when given). It shows at once under a temporary id, replaced by the server's
     * on the response; a failure takes it back out with an error toast. `saved$` emits the created label (or the
     * failure) once; the request runs either way. `tempId` can be used at once, e.g. with `setLabel`.
     */
    createLabel(
        name: string,
        color: LabelColor,
        parentId: number | null = null
    ): { tempId: number; saved$: Observable<LabelDto> } {
        const trimmed = name.trim();
        const parentPath = parentId === null ? '' : (this.rowsById().get(parentId)?.path ?? '');
        const temp: LabelDto = {
            id: this.nextTempLabelId--,
            name: trimmed,
            parent: parentId,
            full_path: parentPath ? parentPath + LABEL_PATH_SEPARATOR + trimmed : trimmed,
            created_at: '',
            metadata: { color },
            built_in: false,
        };
        const resolved = new ReplaySubject<number>(1);
        this.tempLabelIds.set(temp.id, resolved);
        this.pendingLabels.update((labels) => [...labels, temp]);
        const dropTemp = () => {
            this.pendingLabels.update((labels) => labels.filter((label) => label.id !== temp.id));
            this.tempLabelIds.delete(temp.id);
        };
        const result$ = this.resolveId(parentId).pipe(
            mergeMap((realParentId) => this.storage.createLabel(trimmed, realParentId, color)),
            tap((label) => {
                dropTemp();
                // A filter on the temporary label carries over to the real one.
                this.filter.update((values) =>
                    values.map((value) => (value === String(temp.id) ? String(label.id) : value))
                );
                resolved.next(label.id);
                resolved.complete();
            }),
            catchError((err: unknown) => {
                dropTemp();
                this.filter.update((values) => values.filter((value) => value !== String(temp.id)));
                resolved.error(err);
                this.toast.error(extractServerMessage(err) ?? `Failed to create label "${trimmed}".`);
                throw err;
            }),
            shareReplay(1)
        );
        result$.subscribe({ error: () => undefined });
        return { tempId: temp.id, saved$: result$ };
    }

    /** Renames a label and sets its colour; shown at once, back as it was if the server refuses. */
    updateLabel(labelId: number, name: string, color: LabelColor): void {
        const trimmed = name.trim();
        const current = this.rowsById().get(labelId);
        // A label still being created has no server id to rename yet.
        if (!trimmed || labelId < 0 || !current) return;
        if (current.name === trimmed && current.color === color) return;
        this.labelEdits.update((edits) => new Map(edits).set(labelId, { name: trimmed, color }));
        const settle = () =>
            this.labelEdits.update((edits) => {
                const next = new Map(edits);
                next.delete(labelId);
                return next;
            });
        this.storage.renameLabel(labelId, trimmed, color).subscribe({
            next: settle,
            error: (err: unknown) => {
                settle();
                this.toast.error(extractServerMessage(err) ?? `Failed to save label "${trimmed}".`);
            },
        });
    }

    /** What deleting the label touches: the items losing it (or a child label) and its child labels. */
    deleteImpact(labelId: number): { items: string; children: number } {
        const gone = new Set(this.descendants().get(labelId) ?? [labelId]);
        const items = this.items.items().filter((item) => item.labelIds.some((id) => gone.has(id))).length;
        return { items: plural(items, this.items.noun), children: gone.size - 1 };
    }

    /**
     * Deletes the label; the server deletes its child labels too. They are hidden at once; once deleted they leave
     * the filter and the items' label lists.
     */
    deleteLabel(labelId: number): void {
        if (labelId < 0) return;
        const gone = new Set(this.descendants().get(labelId) ?? [labelId]);
        const name = this.rowsById().get(labelId)?.name ?? 'the label';
        this.hiddenLabelIds.update((hidden) => new Set([...hidden, ...gone]));
        const unhide = () => this.hiddenLabelIds.update((hidden) => new Set([...hidden].filter((id) => !gone.has(id))));
        this.storage.deleteLabel(labelId).subscribe({
            next: () => {
                unhide();
                this.filter.update((values) => values.filter((value) => !gone.has(Number(value))));
                const stripped = new Map<string, number[]>();
                for (const item of this.items.items()) {
                    if (item.labelIds.some((id) => gone.has(id))) {
                        stripped.set(
                            item.key,
                            item.labelIds.filter((id) => !gone.has(id))
                        );
                    }
                }
                for (const [key, labels] of this.unsent)
                    this.unsent.set(
                        key,
                        labels.filter((id) => !gone.has(id))
                    );
                if (stripped.size > 0) this.items.setLocal(stripped);
                this.toast.success(`Deleted label "${name}"`);
            },
            error: (err: unknown) => {
                unhide();
                this.toast.error(extractServerMessage(err) ?? `Failed to delete label "${name}".`);
            },
        });
    }

    /** Whether the item has a label change the server may not hold yet (waiting to be sent, or being sent). */
    hasUnsavedChange(key: string): boolean {
        return this.unsent.has(key) || this.sending.has(key);
    }

    /** Per label id, built-in labels included: on all of the items, some, or none. */
    checkStates(keys: readonly string[]): ReadonlyMap<number, LabelCheckState> {
        const byKey = this.itemsByKey();
        const items = keys.map((key) => byKey.get(key)).filter((item) => item !== undefined);
        const counts = new Map<number, number>();
        for (const item of items) {
            for (const id of [...item.labelIds, ...(item.builtInLabelIds ?? [])]) {
                counts.set(id, (counts.get(id) ?? 0) + 1);
            }
        }
        const states = new Map<number, LabelCheckState>();
        for (const [id, count] of counts) states.set(id, count === items.length ? 'all' : 'some');
        return states;
    }

    /** Adds the label to every item (or removes it from all), keeping their other labels. */
    setLabel(keys: readonly string[], labelId: number, add: boolean): void {
        // A label still being created: wait for its server id (nothing if its creation fails).
        if (labelId < 0) {
            this.tempLabelIds.get(labelId)?.subscribe({
                next: (realId) => this.setLabel(keys, realId, add),
                error: () => undefined,
            });
            return;
        }
        const byKey = this.itemsByKey();
        const next = new Map<string, number[]>();
        for (const key of keys) {
            const item = byKey.get(key);
            if (!item || item.labelIds.includes(labelId) === add) continue;
            next.set(key, add ? [...item.labelIds, labelId] : item.labelIds.filter((id) => id !== labelId));
        }
        this.queue(next);
    }

    /** Takes every label off the items. */
    clearLabels(keys: readonly string[]): void {
        const byKey = this.itemsByKey();
        this.queue(new Map(keys.filter((key) => (byKey.get(key)?.labelIds.length ?? 0) > 0).map((key) => [key, []])));
    }

    /** A label's id once the server has given it one (at once for a saved label or none). */
    private resolveId(labelId: number | null): Observable<number | null> {
        if (labelId === null || labelId > 0) return of(labelId);
        return this.tempLabelIds.get(labelId) ?? of(null);
    }

    /** Shows the new lists at once (one write for the whole change) and sends them after the quiet time. */
    private queue(next: ReadonlyMap<string, number[]>): void {
        if (next.size === 0) return;
        const byKey = this.itemsByKey();
        for (const [key, labels] of next) {
            if (!this.beforeUnsent.has(key)) this.beforeUnsent.set(key, [...(byKey.get(key)?.labelIds ?? [])]);
            this.unsent.set(key, labels);
        }
        this.items.setLocal(next);
        this.save$.next();
    }

    /**
     * Sends every unsent list, a few at a time; changes made meanwhile wait for the next batch, so an item's lists
     * reach the server in order. A sent list is shown again once saved (another save's reply may have shown an older
     * one meanwhile); an item that failed goes back to what it had, with one toast for all. Either is skipped for an
     * item changed again meanwhile, whose newer list goes back to the same state if it fails too.
     */
    private sendUnsent(): Observable<unknown> {
        const batch = [...this.unsent];
        const before = new Map(batch.map(([key]) => [key, this.beforeUnsent.get(key) ?? []]));
        this.unsent.clear();
        this.beforeUnsent.clear();
        for (const [key] of batch) this.sending.set(key, (this.sending.get(key) ?? 0) + 1);
        return from(batch).pipe(
            mergeMap(
                ([key, labels]) =>
                    this.items.save(key, labels).pipe(
                        map(() => ({ key, labels, saved: true })),
                        catchError(() => of({ key, labels, saved: false }))
                    ),
                SAVE_CONCURRENCY
            ),
            toArray(),
            tap((results) => {
                const shown = new Map<string, number[]>();
                for (const { key, labels, saved } of results) {
                    const stored = saved ? labels : (before.get(key) ?? []);
                    if (this.unsent.has(key)) this.beforeUnsent.set(key, stored);
                    else shown.set(key, stored);
                }
                if (shown.size > 0) this.items.setLocal(shown);
                const failed = results.filter((result) => !result.saved).length;
                if (failed > 0) this.toast.error(`Failed to update the labels of ${plural(failed, this.items.noun)}`);
            }),
            finalize(() => {
                for (const [key] of batch) {
                    const count = (this.sending.get(key) ?? 1) - 1;
                    if (count > 0) this.sending.set(key, count);
                    else this.sending.delete(key);
                }
            })
        );
    }
}
