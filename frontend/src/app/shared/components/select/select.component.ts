import { _IdGenerator, CdkTrapFocus } from '@angular/cdk/a11y';
import { Overlay, OverlayModule, OverlayPositionBuilder, OverlayRef } from '@angular/cdk/overlay';
import { TemplatePortal } from '@angular/cdk/portal';
import { NgClass, NgTemplateOutlet } from '@angular/common';
import {
    AfterViewInit,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    DOCUMENT,
    ElementRef,
    inject,
    input,
    model,
    output,
    signal,
    TemplateRef,
    ViewChild,
    viewChild,
    ViewContainerRef,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ControlValueAccessor, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { deepEqual, linkOverlayToModalDialog } from '@shared/utils';
import { filter } from 'rxjs';

import { TooltipOnOverflowDirective } from '../../directives/tooltip-on-overflow.directive';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { ButtonComponent } from '../buttons/button/button.component';
import { HiddenItemLockComponent } from '../hidden-item-lock/hidden-item-lock.component';
import { TooltipComponent } from '../tooltip/tooltip.component';

/**
 * An optional trailing action button at the end of an item row. A button with only an icon needs a name, so the label
 * comes with the icon. Clicking it emits `itemAction` and leaves the selection and the panel as they are.
 */
type SelectItemTrailingAction =
    | {
          trailingActionIcon?: undefined;
          trailingActionLabel?: undefined;
          trailingActionPressed?: undefined;
          trailingActionTooltip?: undefined;
      }
    | {
          /** app-svg-icon id of the button (e.g. edit-pencil). */
          trailingActionIcon: string;
          /** Names the button (its aria-label and tooltip), e.g. "Edit". */
          trailingActionLabel: string;
          /**
           * Makes the button a toggle that is on (true) or off (false): said by `aria-pressed`, and shown in the accent
           * color when on. app-select only; app-multi-select ignores it.
           */
          trailingActionPressed?: boolean;
          /** The tooltip, when it should say more than the name, e.g. what a toggle does next. app-select only. */
          trailingActionTooltip?: string;
      };

export type SelectItem<T = unknown> = SelectItemFields<T> & SelectItemTrailingAction;

interface SelectItemFields<T> {
    name: string;
    tip?: string;
    subtitle?: string;
    value: T;
    group?: string;
    icon?: string;
    /** Shown, but not selectable: an option the user may not pick, such as a venv whose build failed. */
    disabled?: boolean;
    /** Why a disabled option can't be picked: its hover, and read after its name. app-multi-select only. */
    disabledReason?: string;
    /**
     * An option the user can't see, shown by its name with the hidden-item lock; the kind names it in the lock's hover
     * ("file"). It can be neither ticked nor unticked. app-multi-select only.
     */
    hiddenKind?: string;
    /** Secondary text between the name and `tip`, muted and truncated: what the option carries,
     *  such as the libraries a venv installs. */
    meta?: string;
    /** CSS color for `tip`, where the text carries a state of its own (a build still running). */
    tipColor?: string;
    /** CSS color (e.g. `var(--success-color)`) of a dot shown before the name, in the trigger, options and readonly value. */
    dotColor?: string;
}

interface SelectItemGroup {
    group: string | null;
    items: SelectItem[];
}

export type SelectVariant = 'default' | 'boxed';

/** A saved item the user can't see, by name; `kind` names it in the lock's tooltip ("this secret"). */
export interface HiddenSelectValue {
    name: string;
    kind: string;
}

let nextSelectId = 0;

@Component({
    selector: 'app-select',
    imports: [
        NgClass,
        NgTemplateOutlet,
        OverlayModule,
        CdkTrapFocus,
        TooltipComponent,
        AppSvgIconComponent,
        HiddenItemLockComponent,
        MatTooltipModule,
        TooltipOnOverflowDirective,
        ButtonComponent,
    ],
    templateUrl: './select.component.html',
    styleUrls: ['./select.component.scss'],
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: SelectComponent,
            multi: true,
        },
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SelectComponent implements ControlValueAccessor, AfterViewInit {
    icon = input<string>('help_outline');
    label = input<string>('');
    required = input<boolean>(false);
    tooltipText = input<string>('');
    /** The field's name for the trigger's tooltip when it has no `label` (e.g. a caption outside the select). */
    tooltip = input<string>('');
    loading = input<boolean>(false);
    mod = input<'default' | 'small'>('default');
    items = input<SelectItem[]>([]);
    placeholder = input<string>('Select option');
    invalid = input<boolean>(false);
    /**
     * Ids of what describes the trigger, e.g. the `app-validation-errors` saying why it is invalid. The reason is said
     * through it alone: a button takes no `aria-invalid`.
     */
    ariaDescribedby = input<string | null>(null);
    locked = input<boolean>(false);
    hideTrigger = input<boolean>(false);
    panelClass = input<string | string[]>('');
    variant = input<SelectVariant>('default');
    /**
     * The list-page toolbar look, for both the trigger and the panel. `toolbar` makes the closed trigger hug-width and
     * transparent, with the dim outline and the chevron in line 16px after the text; and it gives the
     * open panel the bulk-select menu's frame (no height cap, the page background, the 8px radius, the elevated
     * shadow), its hover, and the picked option in the plain text colour. Its 40px row size applies only to the rows
     * of `variant="default"` at `mod="default"`: with `variant="boxed"` the panel takes the toolbar frame while its
     * rows keep the boxed size.
     */
    appearance = input<'default' | 'toolbar'>('default');
    /** Sprite id of the icon that stands for the trigger's text while `iconOnly`; e.g. `filter`. */
    triggerIcon = input<string | null>(null);
    /**
     * Shows `triggerIcon` and the chevron in place of the text, which stays the name and becomes the tooltip.
     * Needs `triggerIcon`: without one it does nothing.
     */
    iconOnly = input<boolean>(false);
    showSearch = input<boolean>(false);
    /**
     * With `showSearch`: the trigger is the search field itself (placeholder: `placeholder`), and the panel has no
     * search row of its own. Focus stays in the field while the panel is open; Tab moves it into the options. The
     * field does not show the selection: it is for a caller that resets the value after each pick.
     */
    searchInTrigger = input<boolean>(false);
    showCreate = input<boolean>(false);
    /**
     * Render each item under a heading taken from its `group`. Off by default: panels that
     * already set `group` on their items were written before any heading was rendered.
     */
    grouped = input<boolean>(false);
    searchPlaceholder = input<string>('Search...');
    /**
     * Narrow `items` to the names that hold the search text. Off for a caller that loads `items` by `searchChange`
     * itself: its search can match more than the name, e.g. an email.
     */
    filterItems = input<boolean>(true);
    transparent = input<boolean>(false);
    searchNotFoundText = input<string>('No items available');
    /** When true, the selected item's tip is shown at the end of the closed trigger too, not only in the list. */
    showTipInTrigger = input<boolean>(false);
    /** When true, the user can commit the search text as a custom value (Enter or clicking the "Use ..." row). */
    allowCustomValue = input<boolean>(false);
    /**
     * When true, renders the selected value as plain text instead of an interactive trigger.
     * Semantically distinct from `locked` (which shows a greyed-out clickable control).
     * Use this for read-only permission views.
     */
    readonly = input<boolean>(false);
    /** Text shown in readonly mode when no value is selected. */
    readonlyEmptyPlaceholder = input<string>('—');
    /**
     * The saved item the user can't see, by name: its id reads as null and the backend keeps it while null is
     * sent back. Shown with a lock while nothing else is picked; `kind` names the item in the lock's tooltip
     * ("You don't have access to this secret"). Picking an option replaces it; it is never offered.
     */
    hiddenValue = input<HiddenSelectValue | null>(null);
    /**
     * Id of an external element that names the select (e.g. a column header). The trigger is then
     * labelled by that element and by its own text, so the selected value is still announced.
     */
    ariaLabelledby = input<string | null>(null);
    /**
     * `data-tour` anchor placed on the trigger button itself. Use when a tour's `clicksTarget` must programmatically
     * open the dropdown — `target.click()` runs on the anchor, and the trigger button carries the `(click)="toggle()"`
     * handler.
     */
    triggerDataAnchor = input<string | null>(null);
    /**
     * Stable `data-tour` anchor for the dropdown panel. The panel renders in a CDK overlay outside this host, so an
     * attribute on the host cannot reach it.
     */
    dropdownDataAnchor = input<string | null>(null);
    /**
     * The text of a button under the open list that empties the value (writes and emits `null`), for a picker whose
     * empty value is not an option of its own. Disabled while nothing is picked. `null` (the default): no button.
     */
    clearLabel = input<string | null>(null);
    /**
     * Per-option `data-tour` anchor, returned per item. A tour can spotlight one specific option inside the open
     * dropdown panel, so the shield punches a hole over just that option while covering the others.
     */
    optionDataAnchorFor = input<((item: SelectItem) => string | null) | null>(null);

    changed = output<unknown>();
    opened = output<void>();
    onCreate = output<void>();
    /** The search text as typed, for a caller that loads `items` by it; cleared ('') when the panel opens or closes. */
    searchChange = output<string>();
    /** Emits item.value when an item's trailing action button (see SelectItem.trailingActionIcon) is clicked. */
    itemAction = output<unknown>();

    selectedValue = model<unknown | null>(null);

    open = signal(false);
    protected readonly search = signal('');

    protected readonly filteredItems = computed<SelectItem[]>(() => {
        const term = this.search().toLowerCase().trim();
        if (!term || !this.filterItems()) return this.items();
        return this.items().filter((i) => i.name.toLowerCase().includes(term));
    });
    /**
     * The options as the panel lays them out: one headingless group when grouping is off, so
     * the template has a single shape to render.
     *
     * Items without a `group` come first and keep no heading -- a picker's leading row, such
     * as a "none" option. They are fixed rows: the search narrows the groups under them and
     * leaves them where they are, so the way out of a search is always on screen.
     *
     * Groups follow in the order they first appear, and the order inside each one is the
     * order of `items`, so a sort the caller applied survives the split. They are built from
     * `filteredItems`, so a search narrows within the groups instead of collapsing them.
     */
    protected readonly groupedItems = computed<SelectItemGroup[]>(() => {
        const items = this.filteredItems();
        if (!this.grouped()) return [{ group: null, items }];

        const pinned = this.items().filter((item) => !item.group);
        const buckets = new Map<string, SelectItem[]>();
        for (const item of items) {
            if (!item.group) continue;
            const bucket = buckets.get(item.group);
            if (bucket) bucket.push(item);
            else buckets.set(item.group, [item]);
        }
        return [
            ...(pinned.length ? [{ group: null, items: pinned }] : []),
            ...[...buckets].map(([group, bucketItems]) => ({ group, items: bucketItems })),
        ];
    });

    /** Whether the panel has a row to show. Not `filteredItems`: in a grouped panel the fixed
     *  rows survive a search, and an "empty" notice under them would contradict them. */
    protected readonly hasVisibleItems = computed(() => this.groupedItems().some((group) => group.items.length > 0));

    protected readonly triggerId = `app-select-trigger-${nextSelectId++}`;
    protected readonly dropdownId = inject(_IdGenerator).getId('app-select-dropdown-');
    protected readonly triggerLabelledBy = computed(() => {
        const labelId = this.ariaLabelledby();
        return labelId ? `${labelId} ${this.triggerId}` : null;
    });
    private controlDisabled = signal(false);
    isDisabled = computed(() => this.controlDisabled() || this.locked());
    protected readonly hasValue = computed(() => this.selectedValue() !== null && this.selectedValue() !== undefined);

    selectedItem = computed(() => {
        const value = this.selectedValue();
        if (value === undefined || value === null) return null;

        return this.items().find((i) => deepEqual(i.value, value)) ?? null;
    });

    protected readonly hasExactMatch = computed(() => {
        const term = this.search().trim().toLowerCase();
        if (!term) return true;
        return this.items().some((i) => i.name.toLowerCase() === term);
    });

    /** Why the picked option can't be picked anew (its `tip` on a disabled option, e.g. a secret without Use). */
    protected readonly selectedLockReason = computed(() => {
        const item = this.selectedItem();
        return item?.disabled ? (item.tip ?? null) : null;
    });
    /** `hiddenValue` while it is what the field holds: the value is still null. */
    protected readonly shownHiddenValue = computed(() => {
        const value = this.selectedValue();
        return value === null || value === undefined ? this.hiddenValue() : null;
    });

    protected readonly displayText = computed<string>(() => {
        const item = this.selectedItem();
        if (item) return item.name;
        const hidden = this.shownHiddenValue();
        if (hidden) return hidden.name;
        const value = this.selectedValue();
        if (this.allowCustomValue() && typeof value === 'string' && value.length) return value;
        return this.placeholder();
    });

    protected readonly searchesInTrigger = computed(() => this.searchInTrigger() && this.showSearch());

    protected readonly showsOnlyIcon = computed(() => this.iconOnly() && !!this.triggerIcon());
    protected readonly triggerTooltip = computed(() => (this.showsOnlyIcon() ? this.displayText() : this.tooltip()));

    /**
     * Value to render in readonly mode: the selected item's name, or a custom-value string
     * (when allowed), or the readonly empty placeholder. Never falls back to the interactive
     * placeholder text.
     */
    protected readonly readonlyDisplayText = computed<string>(() => {
        const item = this.selectedItem();
        if (item) return item.name;
        const hidden = this.shownHiddenValue();
        if (hidden) return hidden.name;
        const value = this.selectedValue();
        if (this.allowCustomValue() && typeof value === 'string' && value.length) return value;
        return this.readonlyEmptyPlaceholder();
    });

    private onChange: (value: unknown) => void = () => {};
    private onTouched: () => void = () => {};

    /** The trigger button, the search-field box (`searchInTrigger`), or the hidden anchor (`hideTrigger`). */
    private readonly triggerBtn = viewChild<ElementRef<HTMLElement>>('triggerBtn');
    private readonly triggerSearchInput = viewChild<ElementRef<HTMLInputElement>>('triggerSearchInput');
    /** The panel's focus trap; the panel is a portal of a template declared here, so the query still finds it. */
    private readonly panelFocusTrap = viewChild(CdkTrapFocus);
    @ViewChild('dropdownTemplate') dropdownTemplate!: TemplateRef<unknown>;

    readonly autofocus = input<boolean>(false);

    private overlayRef!: OverlayRef;
    /** Set while the field is focused from code, so that focus does not reopen the panel. */
    private focusingTriggerSearch = false;

    private overlay = inject(Overlay);
    private overlayPositionBuilder = inject(OverlayPositionBuilder);
    private vcr = inject(ViewContainerRef);
    private destroyRef = inject(DestroyRef);
    private readonly document = inject(DOCUMENT);

    ngAfterViewInit(): void {
        if (this.autofocus()) {
            queueMicrotask(() => this.focus());
        }
    }

    /** Puts the focus on the trigger (the field with `searchInTrigger`), without opening the panel. */
    focus(): void {
        if (this.searchesInTrigger()) this.focusTriggerSearch();
        else this.triggerBtn()?.nativeElement.focus();
    }

    toggle() {
        if (this.isDisabled() || this.readonly()) return;
        this.open() ? this.close() : this.openDropdown();
    }

    openDropdown() {
        const trigger = this.triggerBtn();
        if (trigger) this.openAt(trigger.nativeElement);
    }

    /** Opens the dropdown anchored to originElement. Useful with hideTrigger + a projected trigger. */
    openAt(originElement: HTMLElement, minWidth = 160) {
        if (this.isDisabled() || this.readonly()) return;
        this.opened.emit();
        this.setSearch('');

        const positionStrategy = this.overlayPositionBuilder
            .flexibleConnectedTo(originElement)
            .withPositions([
                { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 4 },
                { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
                { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -4 },
                { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
            ])
            .withPush(false);

        if (this.overlayRef) {
            this.overlayRef.detach();
            this.overlayRef.dispose();
            this.overlayRef = undefined!;
        }

        const triggerWidth = originElement.offsetWidth || 0;
        // A backdrop would cover the search field in the trigger, and a click into the field would close the panel.
        const searchesInTrigger = this.searchesInTrigger();

        this.overlayRef = this.overlay.create({
            positionStrategy,
            scrollStrategy: this.overlay.scrollStrategies.reposition(),
            hasBackdrop: !searchesInTrigger,
            backdropClass: 'cdk-overlay-transparent-backdrop',
            panelClass: this.panelClass() || undefined,
            minWidth: triggerWidth,
            maxWidth: Math.max(triggerWidth, minWidth),
        });
        linkOverlayToModalDialog(this.overlayRef, originElement);

        if (searchesInTrigger) {
            this.overlayRef
                .outsidePointerEvents()
                .pipe(
                    filter((event) => !originElement.contains(event.target as Node | null)),
                    takeUntilDestroyed(this.destroyRef)
                )
                .subscribe(() => this.close());
        } else {
            this.overlayRef
                .backdropClick()
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe(() => this.close());
        }

        this.overlayRef
            .keydownEvents()
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.close());

        const portal = new TemplatePortal(this.dropdownTemplate, this.vcr);
        this.overlayRef.attach(portal);
        this.open.set(true);
    }

    close() {
        // Escape from an option of a panel opened from the field: focus goes back to the field, not to the page.
        const focusWasInPanel =
            this.searchesInTrigger() && !!this.overlayRef?.overlayElement.contains(this.document.activeElement);
        if (this.overlayRef) {
            this.overlayRef.detach();
        }
        this.onTouched();
        this.open.set(false);
        this.setSearch('');
        if (focusWasInPanel) this.focusTriggerSearch();
    }

    protected setSearch(value: string): void {
        if (value === this.search()) return;
        this.search.set(value);
        this.searchChange.emit(value);
    }

    protected openFromTriggerSearch(): void {
        if (this.focusingTriggerSearch || this.open()) return;
        this.openDropdown();
    }

    protected onTriggerSearchClick(): void {
        if (!this.open()) this.openDropdown();
        this.focusTriggerSearch();
    }

    protected onTriggerSearchInput(value: string): void {
        if (!this.open()) this.openDropdown();
        this.setSearch(value);
    }

    /** Enter commits the search as the panel's own search row does; Tab moves into the options, or leaves and closes. */
    protected onTriggerSearchKeydown(event: KeyboardEvent): void {
        if (event.key === 'Enter') {
            // The field sits in the caller's form: Enter must not submit it.
            event.preventDefault();
            this.commitCustomValue();
            return;
        }
        if (event.key !== 'Tab' || !this.open()) return;
        if (!event.shiftKey && this.panelFocusTrap()?.focusTrap.focusFirstTabbableElement()) {
            event.preventDefault();
            return;
        }
        this.close();
    }

    select(item: SelectItem) {
        // Guarded here rather than only in the template: every other path into a selection,
        // `commitCustomValue` among them, goes through this method.
        if (item.disabled) return;
        if (this.isDisabled() || this.readonly()) return;
        this.onChange(item.value);
        this.onTouched();

        this.selectedValue.set(item.value);
        this.changed.emit(item.value);
        this.closeAfterPick();
    }

    /** Empties the value, as the `clearLabel` button under the list does. */
    protected clear(): void {
        if (this.isDisabled() || this.readonly() || !this.hasValue()) return;
        this.onChange(null);
        this.onTouched();
        this.selectedValue.set(null);
        this.changed.emit(null);
        this.close();
        // The panel and the button in it are gone; the focus goes back to the trigger it opened from.
        this.triggerBtn()?.nativeElement.focus();
    }

    protected commitCustomValue() {
        if (this.isDisabled() || this.readonly() || !this.allowCustomValue()) return;
        const value = this.search().trim();
        if (!value) return;

        // If it exactly matches an existing item, prefer selecting that item.
        const match = this.items().find((i) => i.name.toLowerCase() === value.toLowerCase());
        if (match) {
            this.select(match);
            return;
        }

        this.onChange(value);
        this.onTouched();
        this.selectedValue.set(value);
        this.changed.emit(value);
        this.closeAfterPick();
    }

    writeValue(value: unknown): void {
        this.selectedValue.set(value);
    }

    registerOnChange(fn: (value: unknown) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        this.controlDisabled.set(isDisabled);
    }

    /** A pick from the field's panel leaves the field focused and empty, ready for the next search. */
    private closeAfterPick(): void {
        this.close();
        if (this.searchesInTrigger()) this.focusTriggerSearch();
    }

    private focusTriggerSearch(): void {
        this.focusingTriggerSearch = true;
        this.triggerSearchInput()?.nativeElement.focus();
        this.focusingTriggerSearch = false;
    }
}
