import { CdkTrapFocus } from '@angular/cdk/a11y';
import { Overlay, OverlayRef } from '@angular/cdk/overlay';
import { TemplatePortal } from '@angular/cdk/portal';
import { NgTemplateOutlet } from '@angular/common';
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
    TemplateRef,
    untracked,
    viewChild,
    ViewContainerRef,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltipModule } from '@angular/material/tooltip';
import { filter } from 'rxjs';

import { TooltipOnOverflowDirective } from '../../directives/tooltip-on-overflow.directive';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { ButtonComponent } from '../buttons';
import { CheckboxComponent } from '../checkbox/checkbox.component';

export interface ChecklistItem {
    id: number;
    label: string;
    /** Shown after the label, in grey. */
    secondary?: string;
}

/** A selected item; `id` is `null` for one that can only be listed, in read-only mode. */
export interface ChecklistSelectedItem extends Omit<ChecklistItem, 'id'> {
    id: number | null;
}

function hasId(item: ChecklistSelectedItem): item is ChecklistItem {
    return item.id !== null;
}

/**
 * A multi-select of flat items that looks and behaves like the Labels dropdown: the ticks are a draft, Save changes
 * (or Ctrl/Cmd+S) emits the ticked ids and closes, Cancel, Escape and a click outside drop them. The caller owns the
 * items and the trigger's summary; the search text is emitted so the caller can search the server. Ticked items are
 * listed first, and one ticked from a search stays listed once the search is cleared. In `readonly` mode the panel
 * only lists `selectedItems`: no search, no checkboxes, no footer.
 */
@Component({
    selector: 'app-checklist-dropdown',
    imports: [
        CdkTrapFocus,
        NgTemplateOutlet,
        AppSvgIconComponent,
        ButtonComponent,
        CheckboxComponent,
        MatTooltipModule,
        TooltipOnOverflowDirective,
    ],
    templateUrl: './checklist-dropdown.component.html',
    styleUrls: ['./checklist-dropdown.component.scss'],
    host: {
        '(document:keydown)': 'onDocumentKeydown($event)',
    },
})
export class ChecklistDropdownComponent {
    readonly items = input<readonly ChecklistItem[]>([]);
    readonly selectedIds = input<readonly number[]>([]);
    /** The selected items, so a selected item that `items` leaves out is listed (and can be unticked) too. */
    readonly selectedItems = input<readonly ChecklistSelectedItem[]>([]);
    /** The trigger's text, e.g. "2 users selected". */
    readonly summary = input.required<string>();
    readonly searchPlaceholder = input<string>('Search...');
    readonly emptyText = input<string>('Nothing found.');
    readonly loading = input<boolean>(false);
    readonly disabled = input<boolean>(false);
    /** The panel only lists `selectedItems`, without a way to change them. */
    readonly readonly = input<boolean>(false);
    /** Why the trigger is disabled. */
    readonly disabledTooltip = input<string | null>(null);
    readonly ariaLabelledby = input<string | null>(null);

    readonly opened = output<void>();
    readonly closed = output<void>();
    readonly searchChange = output<string>();
    readonly selectionChange = output<number[]>();

    private readonly triggerButton = viewChild<ElementRef<HTMLButtonElement>>('triggerButton');
    private readonly panelTemplate = viewChild.required<TemplateRef<unknown>>('panelTemplate');

    private readonly openState = signal(false);
    readonly isOpen = this.openState.asReadonly();
    protected readonly searchText = signal('');
    /** The ticks while the panel is open, in the order they were made. */
    private readonly draftIds = signal<ReadonlySet<number>>(new Set());
    /** The items ticked while the panel is open, so they stay listed when a later search leaves them out. */
    private readonly tickedItems = signal<ReadonlyMap<number, ChecklistItem>>(new Map());
    /**
     * Ticked items first. The ticks are read untracked: a tick does not move the rows under the pointer, the order is
     * rebuilt when the panel opens, the search changes or new items arrive.
     */
    protected readonly rows = computed<readonly ChecklistItem[]>(() => {
        this.openState();
        const items = this.items();
        const searching = this.searchText().trim() !== '';
        const ticked = untracked(() => this.draftIds());
        const listed = new Set(items.map((item) => item.id));
        const kept = searching
            ? []
            : [...untracked(() => this.tickedItems()).values()].filter(
                  (item) => ticked.has(item.id) && !listed.has(item.id)
              );
        const all = [...kept, ...items];
        return [...all.filter((item) => ticked.has(item.id)), ...all.filter((item) => !ticked.has(item.id))];
    });

    private readonly overlay = inject(Overlay);
    private readonly viewContainerRef = inject(ViewContainerRef);
    private readonly destroyRef = inject(DestroyRef);
    private overlayRef: OverlayRef | null = null;

    constructor() {
        effect(() => {
            if (this.disabled()) untracked(() => this.close());
        });
        this.destroyRef.onDestroy(() => this.overlayRef?.dispose());
    }

    /** Ctrl/Cmd+S while open saves the draft and does not reach a page-level save. */
    protected onDocumentKeydown(event: KeyboardEvent): void {
        if (!this.openState() || this.readonly()) return;
        if ((event.ctrlKey || event.metaKey) && event.code === 'KeyS') {
            event.preventDefault();
            event.stopPropagation();
            this.save();
        }
    }

    protected toggleOpen(): void {
        if (this.openState()) this.close();
        else this.open();
    }

    protected isTicked(id: number): boolean {
        return this.draftIds().has(id);
    }

    protected toggleItem(item: ChecklistItem): void {
        const ticking = !this.draftIds().has(item.id);
        this.draftIds.update((ids) => {
            const next = new Set(ids);
            if (ticking) next.add(item.id);
            else next.delete(item.id);
            return next;
        });
        if (ticking) this.tickedItems.update((items) => new Map(items).set(item.id, item));
    }

    protected clearAll(): void {
        this.draftIds.set(new Set());
    }

    protected setSearch(text: string): void {
        if (text === this.searchText()) return;
        this.searchText.set(text);
        this.searchChange.emit(text);
    }

    /** Escape in the search clears a typed text first; the panel closes on the next one. */
    protected onSearchEscape(event: Event): void {
        if (!this.searchText()) return;
        event.stopPropagation();
        this.setSearch('');
    }

    protected save(): void {
        if (this.readonly()) return;
        this.selectionChange.emit([...this.draftIds()]);
        this.close();
    }

    close(): void {
        if (!this.openState()) return;
        this.overlayRef?.detach();
        this.openState.set(false);
        this.searchText.set('');
        this.triggerButton()?.nativeElement.focus();
        this.closed.emit();
    }

    private open(): void {
        const origin = this.triggerButton()?.nativeElement;
        if (!origin || this.disabled()) return;
        this.draftIds.set(new Set(this.selectedIds()));
        this.tickedItems.set(
            new Map(
                this.selectedItems()
                    .filter(hasId)
                    .map((item) => [item.id, item])
            )
        );
        this.searchText.set('');
        this.overlayRef ??= this.createOverlay(origin);
        // Read on every open: the field can be resized between opens.
        this.overlayRef.updateSize({ width: origin.getBoundingClientRect().width });
        this.overlayRef.attach(new TemplatePortal(this.panelTemplate(), this.viewContainerRef));
        this.openState.set(true);
        this.opened.emit();
    }

    private createOverlay(origin: HTMLElement): OverlayRef {
        const positionStrategy = this.overlay
            .position()
            .flexibleConnectedTo(origin)
            .withPositions([
                { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 2 },
                { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 2 },
                { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -2 },
                { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -2 },
            ])
            .withPush(false)
            .withViewportMargin(8);
        const overlayRef = this.overlay.create({
            positionStrategy,
            scrollStrategy: this.overlay.scrollStrategies.reposition(),
            hasBackdrop: true,
            backdropClass: 'cdk-overlay-transparent-backdrop',
        });
        overlayRef
            .backdropClick()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.close());
        overlayRef
            .keydownEvents()
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.close());
        return overlayRef;
    }
}
