import { OverlayModule } from '@angular/cdk/overlay';
import { Component, computed, ElementRef, inject, input, signal, viewChild } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, CheckboxComponent } from '@shared/components';

import { LabelCheckState, LabelScope, UNLABELED_FILTER_VALUE } from '../../services/label-scope';
import { isClickInOtherDialog, LABEL_POPOVER_MIN_HEIGHT, LABEL_POPOVER_POSITIONS } from './label-picker.component';
import { LabelPopoverShellComponent, LabelPopoverTab } from './label-popover-shell.component';
import { LabelTreeListComponent } from './label-tree-list.component';

export interface ExplorerFilterOption {
    readonly value: string;
    readonly label: string;
    readonly checked: boolean;
}

/** A tab of plain options next to the Labels tab (e.g. the Tools section's Type and Usage). */
export interface ExplorerFilterTab extends LabelPopoverTab {
    readonly options: readonly ExplorerFilterOption[];
    readonly activeCount: number;
    toggle(value: string): void;
    clear(): void;
}

const LABELS_TAB = 'labels';

/**
 * A section header's filter button and its popover: the section's own tabs, then Labels (nested labels and
 * Unlabeled). Ticking applies at once; ticked options combine as ANY within a tab and AND between
 * tabs. Reset All clears every tab, Deselect the one shown. With `canCreate`, "+" creates a label on the Labels tab.
 */
@Component({
    selector: 'app-explorer-filter',
    imports: [
        AppSvgIconComponent,
        ButtonComponent,
        CheckboxComponent,
        LabelPopoverShellComponent,
        LabelTreeListComponent,
        MatTooltip,
        OverlayModule,
    ],
    templateUrl: './explorer-filter.component.html',
    styleUrls: ['./explorer-filter.component.scss'],
})
export class ExplorerFilterComponent {
    readonly scope = input.required<LabelScope>();
    /** What is filtered, for the button's name: "agents", "tools". */
    readonly noun = input.required<string>();
    readonly tabs = input<readonly ExplorerFilterTab[]>([]);
    readonly canCreate = input<boolean>(false);

    private readonly list = viewChild(LabelTreeListComponent);

    protected readonly open = signal<boolean>(false);
    protected readonly activeTab = signal<string>(LABELS_TAB);
    protected readonly search = signal<string>('');

    protected readonly allTabs = computed<LabelPopoverTab[]>(() => [
        ...this.tabs().map(({ id, label, activeCount }) => ({ id, label, active: activeCount > 0 })),
        { id: LABELS_TAB, label: 'Labels', active: this.scope().filter().length > 0 },
    ]);
    /** The plain-option tab shown; null on the Labels tab. */
    protected readonly optionTab = computed<ExplorerFilterTab | null>(
        () => this.tabs().find((tab) => tab.id === this.activeTab()) ?? null
    );
    /** The option tab's options the search leaves. */
    protected readonly visibleOptions = computed<readonly ExplorerFilterOption[]>(() => {
        const term = this.search().trim().toLowerCase();
        const options = this.optionTab()?.options ?? [];
        return term ? options.filter((option) => option.label.toLowerCase().includes(term)) : options;
    });
    protected readonly activeCount = computed<number>(
        () => this.tabs().reduce((sum, tab) => sum + tab.activeCount, 0) + this.scope().filter().length
    );
    protected readonly tabActiveCount = computed<number>(
        () => this.optionTab()?.activeCount ?? this.scope().filter().length
    );
    protected readonly tooltip = computed<string>(() => {
        const count = this.activeCount();
        return count > 0 ? `Filter ${this.noun()} (${count} active)` : `Filter ${this.noun()}`;
    });
    protected readonly labelStates = computed<ReadonlyMap<number, LabelCheckState>>(
        () =>
            new Map(
                this.scope()
                    .filter()
                    .filter((value) => value !== UNLABELED_FILTER_VALUE)
                    .map((value) => [Number(value), 'all'])
            )
    );
    protected readonly unlabeledState = computed<LabelCheckState>(() =>
        this.scope().filter().includes(UNLABELED_FILTER_VALUE) ? 'all' : 'none'
    );
    protected readonly positions = LABEL_POPOVER_POSITIONS;
    protected readonly minHeight = LABEL_POPOVER_MIN_HEIGHT;

    private readonly host: ElementRef<HTMLElement> = inject(ElementRef);

    protected toggleOpen(event: MouseEvent): void {
        event.stopPropagation();
        if (!this.open()) {
            this.activeTab.set(this.allTabs()[0].id);
            this.search.set('');
        }
        this.open.update((open) => !open);
    }

    protected close(): void {
        this.open.set(false);
    }

    protected startCreate(): void {
        this.list()?.startCreate(null);
    }

    protected toggleLabel(labelId: number | string): void {
        const value = String(labelId);
        this.scope().filter.update((values) =>
            values.includes(value) ? values.filter((item) => item !== value) : [...values, value]
        );
    }

    protected resetAll(): void {
        this.tabs().forEach((tab) => tab.clear());
        this.scope().filter.set([]);
    }

    protected deselect(): void {
        const tab = this.optionTab();
        if (tab) tab.clear();
        else this.scope().filter.set([]);
    }

    protected onOutsideClick(event: MouseEvent): void {
        if (isClickInOtherDialog(event, this.host.nativeElement)) return;
        this.close();
    }
}
