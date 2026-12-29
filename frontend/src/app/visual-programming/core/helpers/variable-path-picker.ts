import { Overlay, OverlayRef } from '@angular/cdk/overlay';
import { ComponentPortal } from '@angular/cdk/portal';
import { DestroyRef, inject, signal, ViewContainerRef } from '@angular/core';
import { linkOverlayToModalDialog } from '@shared/utils';

import {
    CreateProposal,
    PickerItem,
    VarPickerFlatComponent,
} from '../../components/input-map/var-picker-flat.component';
import { isPathUnder } from './variable-path.util';

const VARIABLES_PREFIX = 'variables.';

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null;

/** What `insert` tells the picker to do next. `void` and `undefined` both mean "close the picker". */
export interface InsertResult {
    /**
     * Keep the picker open after the write and re-filter it to the input's new value: for a
     * picked container (object or array) the host appends a trailing `.` to the written path so
     * the user can descend into its children.
     */
    keepOpen?: boolean;
}

/**
 * The rows a picker serves, each with an input that holds a `variables.` path: a value input, or a
 * Key-Value node key whose `{…}` placeholder at the caret is the path (see pathOf).
 */
export interface VariablePathPickerRows {
    /** What the picker offers a row, e.g. the flow's variables minus those other rows use. */
    itemsFor(rowIndex: number): PickerItem[];
    /**
     * Puts a picked path into the row's value; `input` is the row input the list is open under.
     * Returns `{ keepOpen: true }` when the row wants the picker to stay open and refresh (e.g.
     * after picking a container, the value becomes `…parent.` so children can be descended into).
     */
    insert(rowIndex: number, path: string, input: HTMLInputElement): InsertResult | void;
    /**
     * The variable path in a typed value, e.g. without a `|default`, or the placeholder at the
     * input's caret. The whole value if left out.
     */
    pathOf?(value: string, input: HTMLInputElement): string;
    /**
     * Opt-in: what the empty-state `＋ Create "<label>"` button should offer for the current query
     * (the text after `variables.` typed in the input). Return null to hide the button, e.g. on an
     * empty or invalid path. When defined together with `create`, the host must be able to actually
     * write the path — otherwise leave both undefined.
     */
    proposeCreate?(rowIndex: number, query: string): CreateProposal | null;
    /** Writes the path the user accepted from the empty-state Create button; the picker then closes. */
    create?(rowIndex: number, segments: string[]): void;
}

/**
 * Splits `variables.foo.bar[0].baz` into `['foo', 'bar', '0', 'baz']` (the leading `variables`
 * prefix is dropped). Keys separate on `.`, array indices come from `[n]`. Any token that is not
 * a key or `[n]` is ignored — well-formed picker paths never hit that path, but it keeps bad
 * input from blowing up. Empty for `'variables'` and `'variables.'`.
 */
export function variablePathToSegments(path: string): string[] {
    if (!path.startsWith(VARIABLES_PREFIX) && path !== 'variables') return [];
    const rest = path === 'variables' ? '' : path.slice(VARIABLES_PREFIX.length);
    if (!rest) return [];
    const segments: string[] = [];
    const tokenPattern = /([^.[\]]+)|\[(\d+)\]/g;
    let match: RegExpExecArray | null;
    while ((match = tokenPattern.exec(rest)) !== null) {
        segments.push(match[1] ?? match[2]);
    }
    return segments;
}

/**
 * Whether the value at `variables.<segments…>` in the start node's state is a container — a
 * non-null object or an array, including empty `{}` and `[]`. Used by the picker's "pick"
 * handler to decide whether to append a trailing `.` and keep the overlay open so the user can
 * descend into children. Returns false when the path does not exist in state.
 */
export function isContainerAtPath(state: Record<string, unknown>, segments: string[]): boolean {
    let current: unknown = state['variables'];
    for (const segment of segments) {
        if (Array.isArray(current)) {
            const index = Number(segment);
            if (!Number.isInteger(index) || index < 0 || index >= current.length) return false;
            current = current[index];
        } else if (isRecord(current) && !Array.isArray(current)) {
            if (!Object.prototype.hasOwnProperty.call(current, segment)) return false;
            current = (current as Record<string, unknown>)[segment];
        } else {
            return false;
        }
    }
    return current !== null && typeof current === 'object';
}

/**
 * Every path under `variables` in the start node's initial state, each parent before its children,
 * labelled relative to `variables.`.
 */
export function buildVariablePickerItems(state: Record<string, unknown>): PickerItem[] {
    const items: PickerItem[] = [];
    const collect = (value: Record<string, unknown>, pathPrefix: string, depth: number): void => {
        // Only nested arrays take `[index]`: the top level always joins with a dot.
        const isArray = depth > 0 && Array.isArray(value);
        for (const key of Object.keys(value)) {
            const fullPath = isArray ? `${pathPrefix}[${key}]` : `${pathPrefix}.${key}`;
            const child = value[key];
            const tag = isRecord(child) ? 'obj' : 'var';
            items.push({
                tag,
                label: fullPath.slice(VARIABLES_PREFIX.length),
                displayLabel: key,
                depth,
                fullPath,
                isArrayItem: isArray,
            });
            if (isRecord(child)) collect(child, fullPath, depth + 1);
        }
    };
    const variables = state['variables'];
    if (isRecord(variables)) collect(variables, 'variables', 0);
    return items;
}

/**
 * What a row is offered when other rows use some paths: a used variable is left out, unless a
 * variable under it is still offered. Then it stays, disabled, so that variable keeps its parent,
 * as `variables.user` stays above `variables.user.id` when another row uses `variables.user`.
 */
export function withoutUsedPaths(items: PickerItem[], usedPaths: ReadonlySet<string>): PickerItem[] {
    const isUsed = (item: PickerItem): boolean => usedPaths.has(item.fullPath);
    return items
        .filter(
            (item) =>
                !isUsed(item) || items.some((other) => !isUsed(other) && isPathUnder(other.fullPath, item.fullPath))
        )
        .map((item) => (isUsed(item) ? { ...item, disabled: true } : item));
}

/** Converts a display value (what the user sees after the "variables" prefix) to the stored form value. */
export function variablesDisplayToFormValue(displayValue: string): string {
    if (!displayValue) return 'variables.';
    if (displayValue.startsWith('.')) return 'variables' + displayValue;
    return 'variables.' + displayValue;
}

/** Strips the `variables` prefix from a stored form value for display (e.g. "variables.topic" → ".topic"). */
export function variablesFormValueToDisplay(formValue: string): string {
    if (!formValue || formValue === 'variables.' || formValue === 'variables') return '';
    if (formValue.startsWith('variables.')) return formValue.slice(9);
    return formValue;
}

/** Enter with no modifier key, as Angular's `keydown.enter` matches it. */
export function isPlainEnter(event: KeyboardEvent): boolean {
    return event.key === 'Enter' && !event.shiftKey && !event.ctrlKey && !event.altKey && !event.metaKey;
}

/**
 * The flow variable picker under the value inputs of the Input List (`InputMapComponent`) and the
 * key-value node's value inputs and key placeholders, for any list of rows: it opens on focus or
 * typing once the path (the value, or what pathOf takes from it) starts with `variables.`, filters by what
 * follows the prefix, closes on an exact match, a pick, Escape (which goes no further), a click
 * outside or the input's blur, and never covers more than one row. Once the user has edited the
 * input and something follows the prefix, its first row that can be picked is highlighted, so Enter
 * picks it; the arrow keys move the highlight, while focus stays in the value input. Hosts pass the
 * input's focus, input, keydown and blur to onFocus, onInput, onKeydown and onBlur, its caret moves
 * without an edit to onCaretMove when pathOf reads the caret, and bind its combobox attributes to
 * isOpenFor, listboxIdFor and activeDescendantFor.
 * Create it in an injection context, e.g. as a component field.
 */
export class VariablePathPicker {
    private readonly overlay = inject(Overlay);
    private readonly viewContainerRef = inject(ViewContainerRef);
    // A signal, so an OnPush host's template bindings on it (aria-expanded) follow.
    private readonly openRowIndex = signal<number | null>(null);
    private overlayRef: OverlayRef | null = null;
    private picker: VarPickerFlatComponent | null = null;
    private anchor: HTMLInputElement | null = null;
    private subscriptions: { unsubscribe(): void }[] = [];

    constructor(private readonly rows: VariablePathPickerRows) {
        inject(DestroyRef).onDestroy(() => this.close());
    }

    /**
     * Rebuilds the picker's visible items from the host's `itemsFor(rowIndex)`. Called after
     * a new variable has been added so the fresh path appears without closing the popover.
     */
    public refreshItems(): void {
        const rowIndex = this.openRowIndex();
        if (rowIndex === null || this.picker === null || this.anchor === null) return;
        const currentPath = this.pathOf(this.anchor);
        const query = currentPath.startsWith(VARIABLES_PREFIX) ? currentPath.slice(VARIABLES_PREFIX.length) : '';
        this.picker.createProposal = this.rows.proposeCreate ? this.rows.proposeCreate(rowIndex, query) : null;
        this.picker.setItems(this.rows.itemsFor(rowIndex), query);
    }

    public isOpenFor(rowIndex: number): boolean {
        return this.openRowIndex() === rowIndex;
    }

    public onFocus(rowIndex: number, event: FocusEvent): void {
        const input = event.target as HTMLInputElement;
        const path = this.pathOf(input);
        if (!path.startsWith(VARIABLES_PREFIX)) return;
        if (this.isExactVariableMatch(rowIndex, path.slice(VARIABLES_PREFIX.length))) return;
        this.open(rowIndex, input);
    }

    /** The user changed the input (typing, deleting, pasting): the edit that lets the first row be preselected. */
    public onInput(rowIndex: number, event: Event): void {
        this.follow(rowIndex, event.target as HTMLInputElement, true);
    }

    /**
     * The input's caret moved without an edit, e.g. on an arrow key or a click, so the path at it
     * (see pathOf) may be another one: the list follows it, but no row is preselected for it.
     */
    public onCaretMove(rowIndex: number, event: Event): void {
        this.follow(rowIndex, event.target as HTMLInputElement, false);
    }

    /**
     * ArrowDown and ArrowUp move the highlight, Enter picks it, Escape closes it. A key the picker takes comes back
     * defaultPrevented, so a host can give Enter its own meaning while nothing is highlighted.
     * (Returns nothing: Angular prevents the default of any template handler that returns false.)
     */
    public onKeydown(rowIndex: number, event: KeyboardEvent): void {
        // An IME is still composing: its keys are not the picker's.
        if (event.isComposing || !this.isOpenFor(rowIndex) || this.picker === null) return;
        if (event.key === 'Escape') {
            // Closes only the picker, here at the input: the panel around it closes on the next Escape.
            event.preventDefault();
            event.stopPropagation();
            this.close();
        } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            this.picker.moveHighlight(event.key === 'ArrowDown' ? 1 : -1);
        } else if (isPlainEnter(event)) {
            const path = this.picker.highlightedPath();
            if (path === null) return;
            event.preventDefault();
            this.pick(rowIndex, path);
        }
    }

    /**
     * Closes once focus leaves the row's input, e.g. on Tab, unless it went into the picker itself
     * (one of its rows, e.g. from a screen reader). A click on a row keeps focus in the input, so it
     * still lands.
     */
    public onBlur(rowIndex: number, event: FocusEvent): void {
        if (!this.isOpenFor(rowIndex)) return;
        const focused = event.relatedTarget as Node | null;
        if (focused && this.overlayRef?.overlayElement.contains(focused)) return;
        this.close();
    }

    /** For the row input's aria-controls: the open list's id, or null. */
    public listboxIdFor(rowIndex: number): string | null {
        return this.isOpenFor(rowIndex) ? (this.picker?.listboxId ?? null) : null;
    }

    /** For the row input's aria-activedescendant: the highlighted row's id, or null. */
    public activeDescendantFor(rowIndex: number): string | null {
        return this.isOpenFor(rowIndex) ? (this.picker?.activeOptionId() ?? null) : null;
    }

    public close(): void {
        this.subscriptions.forEach((subscription) => subscription.unsubscribe());
        this.subscriptions = [];
        this.overlayRef?.dispose();
        this.overlayRef = null;
        this.picker = null;
        this.openRowIndex.set(null);
        this.anchor = null;
    }

    private follow(rowIndex: number, input: HTMLInputElement, byEdit: boolean): void {
        const path = this.pathOf(input);
        if (!path.startsWith(VARIABLES_PREFIX)) {
            if (this.isOpenFor(rowIndex)) this.close();
            return;
        }
        const query = path.slice(VARIABLES_PREFIX.length);
        if (this.isExactVariableMatch(rowIndex, query)) {
            this.close();
            return;
        }
        this.open(rowIndex, input);
        if (this.picker) {
            this.picker.createProposal = this.rows.proposeCreate ? this.rows.proposeCreate(rowIndex, query) : null;
            this.picker.setFilter(query, byEdit);
        }
    }

    private pick(rowIndex: number, path: string): void {
        if (this.anchor === null) {
            this.close();
            return;
        }
        const result = this.rows.insert(rowIndex, path, this.anchor);
        if (result && result.keepOpen) {
            // The host also updated anchor.value so pathOf/refreshItems see the new path.
            this.refreshItems();
            return;
        }
        this.close();
    }

    private pathOf(input: HTMLInputElement): string {
        const value = input.value ?? '';
        return this.rows.pathOf ? this.rows.pathOf(value, input) : value;
    }

    private isExactVariableMatch(rowIndex: number, query: string): boolean {
        const trimmed = query.trim();
        if (!trimmed) return false;
        return this.rows.itemsFor(rowIndex).some((item) => !item.disabled && item.label === trimmed);
    }

    private open(rowIndex: number, anchor: HTMLInputElement): void {
        if (this.isOpenFor(rowIndex)) return;
        this.close();

        this.openRowIndex.set(rowIndex);
        this.anchor = anchor;

        const positionStrategy = this.overlay
            .position()
            .flexibleConnectedTo(anchor)
            .withPositions([
                { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 4 },
                { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -4 },
                { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
            ])
            .withViewportMargin(8);

        const overlayRef = this.overlay.create({
            positionStrategy,
            scrollStrategy: this.overlay.scrollStrategies.reposition(),
            hasBackdrop: false,
        });
        this.overlayRef = overlayRef;
        // Opened from a modal dialog, the list joins it for screen readers; elsewhere this does nothing.
        linkOverlayToModalDialog(overlayRef, anchor);

        const picker = overlayRef.attach(new ComponentPortal(VarPickerFlatComponent, this.viewContainerRef)).instance;
        this.picker = picker;
        const currentPath = this.pathOf(anchor);
        const query = currentPath.startsWith(VARIABLES_PREFIX) ? currentPath.slice(VARIABLES_PREFIX.length) : '';
        picker.createProposal = this.rows.proposeCreate ? this.rows.proposeCreate(rowIndex, query) : null;
        picker.setItems(this.rows.itemsFor(rowIndex), query);

        this.subscriptions = [
            picker.pathSelected.subscribe((path: string) => this.pick(rowIndex, path)),
            picker.createRequested.subscribe((segments: string[]) => {
                this.rows.create?.(rowIndex, segments);
            }),
            overlayRef.outsidePointerEvents().subscribe((pointerEvent: MouseEvent) => {
                const target = pointerEvent.target as Node | null;
                if (this.anchor && target && (target === this.anchor || this.anchor.contains(target))) {
                    return;
                }
                this.close();
            }),
        ];
    }
}
