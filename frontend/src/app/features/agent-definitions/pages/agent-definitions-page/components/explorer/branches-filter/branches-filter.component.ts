import { LiveAnnouncer } from '@angular/cdk/a11y';
import { CdkDrag, CdkDragDrop, CdkDropList } from '@angular/cdk/drag-drop';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    ElementRef,
    inject,
    Injector,
    input,
    output,
    viewChildren,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import {
    EXPLORER_SECTIONS,
    ExplorerSectionDef,
    ExplorerSectionId,
    LOCKED_SECTION_COUNT,
} from '../../../../../models/explorer.model';

export interface ExplorerSectionMove {
    id: ExplorerSectionId;
    index: number;
}

/** One row per section: ticking one shows or hides it at once; dragging a row (or Alt+Up/Down) moves the section. */
@Component({
    selector: 'app-branches-filter',
    imports: [AppSvgIconComponent, CdkDrag, CdkDropList, MatTooltip],
    templateUrl: './branches-filter.component.html',
    styleUrls: ['./branches-filter.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BranchesFilterComponent {
    readonly selected = input.required<Set<ExplorerSectionId>>();
    readonly order = input.required<ExplorerSectionId[]>();

    readonly selectedChange = output<Set<ExplorerSectionId>>();
    readonly move = output<ExplorerSectionMove>();

    private readonly rows = viewChildren<ElementRef<HTMLElement>>('row');

    protected readonly sections = computed<ExplorerSectionDef[]>(() =>
        this.order().flatMap((id) => EXPLORER_SECTIONS.filter((section) => section.id === id))
    );

    /** Nothing drops above a locked section. */
    protected readonly canDropAt = (index: number): boolean => index >= LOCKED_SECTION_COUNT;

    private readonly announcer = inject(LiveAnnouncer);
    private readonly injector = inject(Injector);

    protected isChecked(id: ExplorerSectionId): boolean {
        return this.selected().has(id);
    }

    protected toggle(section: ExplorerSectionDef): void {
        if (section.locked) return;
        const next = new Set(this.selected());
        if (next.has(section.id)) next.delete(section.id);
        else next.add(section.id);
        this.selectedChange.emit(next);
    }

    protected onDrop(event: CdkDragDrop<ExplorerSectionDef[], ExplorerSectionDef[], ExplorerSectionDef>): void {
        if (event.previousIndex === event.currentIndex) return;
        this.move.emit({ id: event.item.data.id, index: event.currentIndex });
    }

    /** Alt+ArrowUp / Alt+ArrowDown moves the focused row one place; the focus stays on it. */
    protected onRowKeydown(event: KeyboardEvent, section: ExplorerSectionDef, index: number): void {
        if (!event.altKey || section.locked) return;
        const step = event.key === 'ArrowUp' ? -1 : event.key === 'ArrowDown' ? 1 : 0;
        if (step === 0) return;
        event.preventDefault();
        const target = index + step;
        if (!this.canDropAt(target) || target >= this.order().length) return;
        this.move.emit({ id: section.id, index: target });
        this.announcer.announce(`${section.filterLabel} moved to position ${target + 1} of ${this.order().length}`);
        afterNextRender(() => this.focusRow(section.id), { injector: this.injector });
    }

    private focusRow(id: ExplorerSectionId): void {
        this.rows()
            .find((row) => row.nativeElement.dataset['sectionId'] === id)
            ?.nativeElement.focus();
    }
}
