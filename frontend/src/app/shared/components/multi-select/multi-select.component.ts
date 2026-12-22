import { _IdGenerator, CdkTrapFocus } from '@angular/cdk/a11y';
import { ConnectedPosition, Overlay, OverlayPositionBuilder, OverlayRef } from '@angular/cdk/overlay';
import { TemplatePortal } from '@angular/cdk/portal';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    inject,
    input,
    model,
    OnInit,
    output,
    signal,
    TemplateRef,
    ViewChild,
    ViewContainerRef,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltipModule } from '@angular/material/tooltip';
import { linkOverlayToModalDialog } from '@shared/utils';
import { filter } from 'rxjs';

import { TooltipOnOverflowDirective } from '../../directives/tooltip-on-overflow.directive';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { ButtonComponent } from '../buttons';
import { CheckboxComponent } from '../checkbox/checkbox.component';
import { HiddenItemLockComponent } from '../hidden-item-lock/hidden-item-lock.component';
import { SelectItem } from '../select/select.component';

interface GroupedItems {
    group: string | null;
    items: SelectItem[];
}

export type MultiSelectOrigin = HTMLElement | { x: number; y: number; width?: number; height?: number };

@Component({
    selector: 'app-multi-select',
    imports: [
        AppSvgIconComponent,
        CheckboxComponent,
        ButtonComponent,
        CdkTrapFocus,
        HiddenItemLockComponent,
        MatTooltipModule,
        TooltipOnOverflowDirective,
    ],
    templateUrl: './multi-select.component.html',
    styleUrls: ['./multi-select.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class MultiSelectComponent implements OnInit {
    icon = input<string>('');
    label = input<string>('Select items...');
    searchPlaceholder = input<string>('Search...');
    items = input<SelectItem[]>([]);
    selectedValues = model<unknown[]>([]);
    selectionChange = output<unknown[]>();
    /** Emits the group name when a group header's trailing action button (see groupActionIcon) is clicked. */
    groupAction = output<string>();
    /** Emits item.value when an item's trailing action button (see SelectItem.trailingActionIcon) is clicked. */
    itemAction = output<unknown>();

    grouped = input<boolean>(false);
    showSearch = input<boolean>(true);
    checkboxPosition = input<'left' | 'right'>('right');
    color = input<'primary' | 'white'>('primary');
    disabled = input<boolean>(false);
    panelWidth = input<string>('338px');
    panelHeight = input<string>('475px');
    emptyText = input<string>('No items available');
    allowFlip = input<boolean>(false);

    /** When true the default trigger button is not rendered.
     *  Use openAt(element) to open the dropdown anchored to an external element. */
    hideTrigger = input<boolean>(false);

    /** Maps a group name to an app-svg-icon id, rendered before the group label. */
    groupIcons = input<Record<string, string>>({});
    /** Show a "selected/total" count after each group label. */
    showGroupCounts = input<boolean>(false);
    /** When false, group labels render in natural case instead of uppercase. */
    uppercaseGroupLabels = input<boolean>(true);
    /** Maps a group name to an app-svg-icon id, rendered as a trailing action button on that group's header row.
     *  Groups present here are "pinned": their header is always rendered, even when they have zero items. */
    groupActionIcon = input<Record<string, string>>({});
    /** Maps a group name to the name (aria-label and tooltip) of its trailing action button, e.g. "Edit group". */
    groupActionLabel = input<Record<string, string>>({});
    /** Show a "Clear Filter" button in the footer that deselects all items without saving. */
    showClearFilter = input<boolean>(false);
    /** Text of the primary (save) button. */
    saveLabel = input<string>('Save selection');
    /** When set, a header with this title and a "selected / total" count tops the dropdown. */
    headerTitle = input<string | null>(null);
    /** When set, a footer button with this text ticks every item without saving (e.g. "Show All"). */
    selectAllLabel = input<string | null>(null);
    /**
     * `outlined`: the table column picker's look — rows keep their look when checked (the checkbox alone
     * shows the state), light checkboxes, and line-coloured frame and row borders.
     */
    variant = input<'default' | 'outlined'>('default');
    readonlyView = input<boolean>(false);
    /** When true (default), selected items float to the top of the list (within their group). */
    sortSelectedToTop = input<boolean>(true);

    isOpen = signal(false);
    search = signal('');
    tempSelected = signal<unknown[]>([]);
    projectedTriggerEl = signal<HTMLElement | null>(null);

    groupedFiltered = computed<GroupedItems[]>(() => {
        const search = this.search().toLowerCase();
        const selected = this.tempSelected();

        const filtered = this.items().filter((i) => i.name.toLowerCase().includes(search));
        const filteredItems = this.sortSelectedToTop()
            ? filtered.sort((a, b) => Number(selected.includes(b.value)) - Number(selected.includes(a.value)))
            : filtered;

        // Grouping disabled
        if (!this.grouped()) {
            return [
                {
                    group: null,
                    items: filteredItems,
                },
            ];
        }

        // Grouping enabled
        const map = new Map<string, SelectItem[]>();

        for (const item of filteredItems) {
            const group = item.group ?? 'Other';

            if (!map.has(group)) {
                map.set(group, []);
            }

            map.get(group)!.push(item);
        }

        // Pinned/action groups always render their header, even with zero items, and come first.
        const pinnedGroups = Object.keys(this.groupActionIcon());
        const result: GroupedItems[] = [];

        for (const group of pinnedGroups) {
            result.push({ group, items: map.get(group) ?? [] });
            map.delete(group);
        }

        for (const [group, items] of map.entries()) {
            result.push({ group, items });
        }

        return result;
    });

    readonly hasResults = computed(() => this.groupedFiltered().some((g) => g.items.length > 0));

    readonly groupCounts = computed<Map<string, { selected: number; total: number }>>(() => {
        const map = new Map<string, { selected: number; total: number }>();
        const selected = this.tempSelected();

        for (const item of this.items()) {
            const group = item.group ?? 'Other';

            if (!map.has(group)) {
                map.set(group, { selected: 0, total: 0 });
            }

            const entry = map.get(group)!;
            entry.total += 1;
            if (selected.includes(item.value)) {
                entry.selected += 1;
            }
        }

        return map;
    });

    @ViewChild('triggerBtn') triggerBtn?: ElementRef<HTMLElement>;
    @ViewChild('dropdownTemplate') dropdownTemplate!: TemplateRef<unknown>;

    protected readonly dropdownId = inject(_IdGenerator).getId('multi-select-dropdown-');

    private overlayRef!: OverlayRef;
    private readonly hostElement = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

    private overlay = inject(Overlay);
    private overlayPositionBuilder = inject(OverlayPositionBuilder);
    private vcr = inject(ViewContainerRef);
    private destroyRef = inject(DestroyRef);

    ngOnInit() {
        this.tempSelected.set([...this.selectedValues()]);
    }

    toggle() {
        if (this.disabled()) return;
        this.isOpen() ? this.close() : this.openDropdown();
    }

    openDropdown(): void {
        if (this.disabled()) return;
        const el = this.projectedTriggerEl() ?? this.triggerBtn?.nativeElement;
        if (el) this.openAt(el);
    }

    registerTrigger(el: ElementRef<HTMLElement>): void {
        this.projectedTriggerEl.set(el.nativeElement);
    }

    /**
     * @param positions Optional full override of the dropdown position list; used verbatim when a
     *  non-empty array is passed, otherwise the default below-the-trigger list applies (extended
     *  with flip-above positions when `allowFlip` is set). Exists for side-opening submenu
     *  flyouts, which must fly out beside their anchor row rather than below it.
     */
    openAt(originElement: MultiSelectOrigin, seedValues?: unknown[], positions?: ConnectedPosition[]): void {
        if (this.disabled()) return;
        const defaultPositions: ConnectedPosition[] = [
            // Below, left-aligned with trigger
            { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 4 },
            // Below, right-aligned with trigger (when right edge would clip)
            { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
        ];
        if (this.allowFlip()) {
            defaultPositions.push(
                { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -4 },
                { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 }
            );
        }
        const resolvedPositions: ConnectedPosition[] =
            Array.isArray(positions) && positions.length > 0 ? positions : defaultPositions;

        const positionStrategy = this.overlayPositionBuilder
            .flexibleConnectedTo(originElement)
            .withPositions(resolvedPositions)
            .withPush(this.allowFlip())
            .withFlexibleDimensions(true)
            .withViewportMargin(8);

        if (this.overlayRef) {
            this.overlayRef.detach();
            this.overlayRef.dispose();
            this.overlayRef = undefined!;
        }

        this.overlayRef = this.overlay.create({
            positionStrategy,
            scrollStrategy: this.overlay.scrollStrategies.reposition(),
            hasBackdrop: true,
            backdropClass: 'transparent-backdrop',
        });
        // A point origin (a context menu) has no element; the host sits in the same dialog.
        linkOverlayToModalDialog(
            this.overlayRef,
            originElement instanceof HTMLElement ? originElement : this.hostElement
        );

        this.overlayRef
            .backdropClick()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.close());

        this.overlayRef
            .keydownEvents()
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.close());

        this.tempSelected.set([...(seedValues ?? this.selectedValues())]);
        this.search.set('');
        const portal = new TemplatePortal(this.dropdownTemplate, this.vcr);
        this.overlayRef.attach(portal);
        this.isOpen.set(true);
    }

    close() {
        if (this.overlayRef) {
            this.overlayRef.detach();
        }
        this.isOpen.set(false);
    }

    isChecked(value: unknown) {
        return this.tempSelected().includes(value);
    }

    /** Distinguishes a Tabler font-icon class (e.g. "ti ti-robot") from an app-svg-icon id. */
    isTablerIcon(icon: string): boolean {
        return icon.startsWith('ti ') || icon.startsWith('ti-');
    }

    /**
     * Whether the user may not change the item now. A disabled item can't be ticked, but a ticked one may be unticked
     * (removing a reference needs nothing); an item the user can't see (`hiddenKind`) can be neither.
     */
    isLocked(item: SelectItem): boolean {
        return !!item.hiddenKind || (!!item.disabled && !this.isChecked(item.value));
    }

    /** The name a screen reader reads for an item: a locked one's reason follows its name. */
    itemLabel(item: SelectItem): string {
        return this.isLocked(item) && item.disabledReason ? `${item.name}. ${item.disabledReason}` : item.name;
    }

    /** Ticks or unticks the item of `value`, unless it is locked (`isLocked`). */
    toggleValue(value: unknown) {
        if (this.readonlyView()) return;
        const item = this.items().find((candidate) => candidate.value === value);
        if (item && this.isLocked(item)) return;
        const arr = [...this.tempSelected()];
        const i = arr.indexOf(value);
        if (i >= 0) arr.splice(i, 1);
        else arr.push(value);
        this.tempSelected.set(arr);
    }

    onGroupAction(event: Event, group: string): void {
        event.stopPropagation();
        this.commitPendingSelection();
        this.groupAction.emit(group);
    }

    onItemAction(event: Event, value: unknown): void {
        event.stopPropagation();
        this.commitPendingSelection();
        this.itemAction.emit(value);
    }

    cancel() {
        this.tempSelected.set([...this.selectedValues()]);
        this.close();
    }

    clearFilter() {
        this.tempSelected.set([]);
    }

    /** Ticks every enabled item; a disabled item keeps its current state. */
    selectAll(): void {
        const current = this.tempSelected();
        this.tempSelected.set(
            this.items()
                .filter((item) => !item.disabled || current.includes(item.value))
                .map((item) => item.value)
        );
    }

    save() {
        this.commitPendingSelection();
        this.close();
    }

    private commitPendingSelection(): void {
        const pending = this.tempSelected();
        const current = this.selectedValues();
        if (pending.length === current.length && pending.every((v) => current.includes(v))) return;

        this.selectionChange.emit(pending);
        this.selectedValues.set(pending);
    }
}
