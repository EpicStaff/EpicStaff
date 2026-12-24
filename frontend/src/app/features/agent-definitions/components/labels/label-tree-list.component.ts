import {
    afterNextRender,
    afterRenderEffect,
    Component,
    computed,
    ElementRef,
    inject,
    Injector,
    input,
    output,
    signal,
    viewChild,
    viewChildren,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    CheckboxComponent,
    ConfirmationDialogService,
    LabelColorPickerComponent,
} from '@shared/components';
import { LabelColor } from '@shared/models';
import { escapeHtml } from '@shared/utils';

import { LabelCheckState, LabelRow, LabelScope } from '../../services/label-scope';

/** The inline row that creates a label (under `parentId`) or edits one. */
type LabelEditor = { mode: 'create'; parentId: number | null } | { mode: 'edit'; labelId: number };

type ListEntry =
    | {
          kind: 'row';
          key: string;
          row: LabelRow;
          state: LabelCheckState;
          /** Indentation level: a locked built-in label shows flat, as its parent label is left out. */
          depth: number;
          expanded: boolean;
          /** The box can't be changed: a built-in label on the items being edited. */
          locked: boolean;
          /** The chevron shows: it has child labels and no search is narrowing the list. */
          collapsible: boolean;
      }
    | { kind: 'editor'; key: string; depth: number; editing: LabelRow | null };

/** Indentation of a child label row, per level. */
const INDENT_PX = 16;

/**
 * A scope's labels as checkbox rows: child labels indented under a chevron, a search narrowing them (with their
 * parents for context), "Label not found" when nothing matches. With `editable`, hovering a row shows a pen (edit
 * inline, with delete) and a "+" (create a child label); `startCreate` opens the inline create row.
 */
@Component({
    selector: 'app-label-tree-list',
    imports: [AppSvgIconComponent, CheckboxComponent, LabelColorPickerComponent, MatTooltip],
    templateUrl: './label-tree-list.component.html',
    styleUrls: ['./label-tree-list.component.scss'],
})
export class LabelTreeListComponent {
    readonly scope = input.required<LabelScope>();
    readonly search = input<string>('');
    /** Per label id; a label missing from the map is unticked. */
    readonly states = input<ReadonlyMap<number, LabelCheckState>>(new Map());
    /** The "Unlabeled" row's state; no such row when null. */
    readonly unlabeled = input<LabelCheckState | null>(null);
    /** Rows can be edited, deleted and given child labels, and labels created. */
    readonly editable = input<boolean>(false);
    /**
     * The rows edit items' labels (the picker): a built-in label shows only while an item carries it, and its box is
     * disabled, as nobody can attach or detach one. Otherwise (a filter) every built-in label shows and ticks.
     */
    readonly lockBuiltIn = input<boolean>(false);
    readonly toggle = output<number>();
    readonly toggleUnlabeled = output<void>();
    /** A label was created here, under its temporary id (see `LabelScope.createLabel`). */
    readonly created = output<number>();

    private readonly editorInput = viewChild<ElementRef<HTMLInputElement>>('editorInput');
    private readonly list = viewChild.required<ElementRef<HTMLElement>>('list');
    private readonly editButtons = viewChildren<ElementRef<HTMLButtonElement>>('editButton');

    /** Labels whose child labels show; every label starts collapsed. */
    protected readonly expanded = signal<ReadonlySet<number>>(new Set());
    protected readonly editor = signal<LabelEditor | null>(null);
    protected readonly editorColor = signal<LabelColor>(LabelColor.Default);

    protected readonly searching = computed<boolean>(() => this.search().trim() !== '');

    /** The rows to show, with the inline editor in its place. */
    protected readonly entries = computed<ListEntry[]>(() => {
        const rows = this.visibleRows();
        const editor = this.editor();
        const states = this.states();
        const expanded = this.expanded();
        const searching = this.searching();
        const lockBuiltIn = this.lockBuiltIn();
        const entries: ListEntry[] = [];
        for (const row of rows) {
            if (editor?.mode === 'edit' && editor.labelId === row.id) {
                entries.push({ kind: 'editor', key: 'editor', depth: row.depth, editing: row });
                continue;
            }
            entries.push({
                kind: 'row',
                key: `label:${row.id}`,
                row,
                state: states.get(row.id) ?? 'none',
                depth: lockBuiltIn && row.builtIn ? 0 : row.depth,
                expanded: expanded.has(row.id),
                locked: lockBuiltIn && row.builtIn,
                collapsible: row.hasChildren && !searching && !(lockBuiltIn && row.builtIn),
            });
            if (editor?.mode === 'create' && editor.parentId === row.id) {
                entries.push({ kind: 'editor', key: 'editor', depth: row.depth + 1, editing: null });
            }
        }
        if (
            editor?.mode === 'create' &&
            (editor.parentId === null || !rows.some((row) => row.id === editor.parentId))
        ) {
            entries.push({ kind: 'editor', key: 'editor', depth: 0, editing: null });
        }
        return entries;
    });

    /** The "Unlabeled" row shows when asked for and the search, if any, matches its name. */
    protected readonly unlabeledShown = computed<boolean>(
        () => this.unlabeled() !== null && 'unlabeled'.includes(this.search().trim().toLowerCase())
    );

    protected readonly isEmpty = computed<boolean>(() => this.entries().length === 0 && !this.unlabeledShown());
    protected readonly indent = INDENT_PX;

    /**
     * Without a search: every row not under a collapsed label (a built-in label shown flat never hides any). With one: the labels whose name matches, with their
     * parent labels for context.
     */
    private readonly visibleRows = computed<LabelRow[]>(() => {
        const rows = this.listedRows();
        const term = this.search().trim().toLowerCase();
        if (term) {
            const byId = this.scope().rowsById();
            const keep = new Set<number>();
            for (const row of rows) {
                if (!row.name.toLowerCase().includes(term)) continue;
                for (let current: LabelRow | undefined = row; current && !keep.has(current.id); ) {
                    keep.add(current.id);
                    current = current.parentId === null ? undefined : byId.get(current.parentId);
                }
            }
            return rows.filter((row) => keep.has(row.id));
        }
        const expanded = this.expanded();
        const editor = this.editor();
        const lockBuiltIn = this.lockBuiltIn();
        const visible: LabelRow[] = [];
        let hiddenBelowDepth: number | null = null;
        for (const row of rows) {
            if (hiddenBelowDepth !== null && row.depth > hiddenBelowDepth) continue;
            hiddenBelowDepth = null;
            visible.push(row);
            // A label getting a new child label stays open, so the create row shows under it.
            const opening = editor?.mode === 'create' && editor.parentId === row.id;
            const flat = lockBuiltIn && row.builtIn;
            if (row.hasChildren && !expanded.has(row.id) && !opening && !flat) hiddenBelowDepth = row.depth;
        }
        return visible;
    });

    /** The scope's rows, less the built-in labels none of the edited items carry (see `lockBuiltIn`). */
    private readonly listedRows = computed<LabelRow[]>(() => {
        const rows = this.scope().rows();
        if (!this.lockBuiltIn()) return rows;
        const states = this.states();
        return rows.filter((row) => !row.builtIn || states.has(row.id));
    });

    /** The inline name field takes the focus as it appears. */
    private readonly focusEditor = afterRenderEffect(() => {
        if (this.editor()) this.editorInput()?.nativeElement.focus();
    });

    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly injector = inject(Injector);
    /** What opened the create row: the "+" of a label or of the popover. */
    private createTrigger: HTMLElement | null = null;

    /** Opens the inline create row: at the bottom of the list, or right under `parentId`. */
    startCreate(parentId: number | null): void {
        this.createTrigger = document.activeElement as HTMLElement | null;
        this.editorColor.set(this.scope().nextColor());
        // The parent stays open after the create row closes, so the new child label shows.
        if (parentId !== null) this.expanded.update((current) => new Set(current).add(parentId));
        this.editor.set({ mode: 'create', parentId });
    }

    protected startEdit(row: LabelRow): void {
        this.editorColor.set(row.color);
        this.editor.set({ mode: 'edit', labelId: row.id });
    }

    protected toggleExpanded(labelId: number): void {
        this.expanded.update((current) => {
            const next = new Set(current);
            if (!next.delete(labelId)) next.add(labelId);
            return next;
        });
    }

    /** Enter or ✓: creates or saves; an empty name only closes the row. */
    protected confirm(name: string): void {
        const editor = this.editor();
        this.closeEditor();
        if (!editor || !name.trim()) return;
        if (editor.mode === 'edit') {
            this.scope().updateLabel(editor.labelId, name, this.editorColor());
            return;
        }
        this.created.emit(this.scope().createLabel(name, this.editorColor(), editor.parentId).tempId);
    }

    /** Escape closes the row only, not the popover around it. */
    protected cancel(event?: Event): void {
        event?.stopPropagation();
        this.closeEditor();
    }

    /** The focus goes back to what opened the inline row, which takes the focused field or button with it. */
    private closeEditor(): void {
        const editor = this.editor();
        this.editor.set(null);
        if (editor?.mode === 'edit') this.focusAfterRender(() => this.editButtonOf(editor.labelId));
        else this.focusAfterRender(() => this.createTrigger);
    }

    /** The list itself takes the focus when the target is gone, so it never drops out of the popover. */
    private focusAfterRender(target: () => HTMLElement | null | undefined): void {
        afterNextRender(
            () => {
                const element = target();
                (element?.isConnected ? element : this.list().nativeElement).focus();
            },
            { injector: this.injector }
        );
    }

    private editButtonOf(labelId: number): HTMLElement | undefined {
        return this.editButtons().find((button) => button.nativeElement.dataset['labelId'] === String(labelId))
            ?.nativeElement;
    }

    /** Asks first: the label leaves its items, and its child labels are deleted with it. */
    protected delete(row: LabelRow): void {
        const impact = this.scope().deleteImpact(row.id);
        const children = impact.children
            ? ` Its ${impact.children} child ${impact.children === 1 ? 'label is' : 'labels are'} deleted too.`
            : '';
        this.editor.set(null);
        this.confirmationDialog
            .confirm({
                title: `Delete label "${row.name}"?`,
                message: escapeHtml(`It's removed from ${impact.items}.${children}`),
                confirmText: 'Delete',
                cancelText: 'Cancel',
                type: 'danger',
            })
            .subscribe((result) => {
                if (result === true) this.scope().deleteLabel(row.id);
                this.focusAfterRender(() => this.editButtonOf(row.id));
            });
    }
}
