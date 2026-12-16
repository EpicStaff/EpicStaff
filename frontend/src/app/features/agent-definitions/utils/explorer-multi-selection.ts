import { signal } from '@angular/core';

/**
 * A multi-selection of explorer rows, like the storage tree's: Ctrl/Cmd + click toggles a row, Shift + click selects
 * the range from the anchor (the last row clicked without Shift) in the order `order()` gives, and a plain click
 * clears it and becomes the anchor. Rows are identified by a key, so an item shown twice is selected once.
 */
export class ExplorerMultiSelection {
    private readonly selection = signal<ReadonlySet<string>>(new Set());
    private anchor: string | null = null;

    readonly keys = this.selection.asReadonly();

    constructor(private readonly order: () => string[]) {}

    has(key: string): boolean {
        return this.selection().has(key);
    }

    toggle(key: string): void {
        this.selection.update((current) => {
            const next = new Set(current);
            if (next.has(key)) next.delete(key);
            else next.add(key);
            return next;
        });
        this.anchor = key;
    }

    selectRangeTo(key: string): void {
        const order = this.order();
        const to = order.indexOf(key);
        if (to === -1) return;
        const from = this.anchor ? order.indexOf(this.anchor) : -1;
        const [start, end] = from === -1 ? [to, to] : [Math.min(from, to), Math.max(from, to)];
        this.selection.set(new Set(order.slice(start, end + 1)));
    }

    /** Selects exactly these keys (e.g. every row shown). */
    selectAll(keys: string[]): void {
        this.selection.set(new Set(keys));
    }

    /** Empties the selection; a key given becomes the anchor of the next Shift + click. */
    clear(anchor?: string): void {
        if (this.selection().size > 0) this.selection.set(new Set());
        if (anchor !== undefined) this.anchor = anchor;
    }

    /** Drops keys that no longer exist, e.g. after a delete. */
    remove(keys: string[]): void {
        const gone = new Set(keys);
        this.selection.update((current) => new Set([...current].filter((key) => !gone.has(key))));
    }
}
