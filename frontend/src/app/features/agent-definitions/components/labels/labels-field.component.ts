import { Component, computed, input, signal } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';

import { LabelRow, LabelScope } from '../../services/label-scope';
import { LabelPickerComponent } from './label-picker.component';

interface LabelChip {
    readonly row: LabelRow;
    /** A child label shows only its own name after a slash ("/Blog"); its full path is the tooltip. */
    readonly text: string;
    readonly tooltip: string;
}

/**
 * A detail pane's Labels field: a chip per label in its colour, then "Manage Labels", or "+ Add Label" while there
 * are none; either opens the label picker. Before the item exists (`itemKey` null), `pendingLabelIds` shows the
 * labels it will get, read-only.
 */
@Component({
    selector: 'app-labels-field',
    imports: [LabelPickerComponent, MatTooltip],
    templateUrl: './labels-field.component.html',
    styleUrls: ['./labels-field.component.scss'],
})
export class LabelsFieldComponent {
    readonly scope = input.required<LabelScope>();
    readonly itemKey = input<string | null>(null);
    readonly pendingLabelIds = input<readonly number[]>([]);
    readonly editable = input<boolean>(false);

    /** The button the picker is open at; null while closed. */
    protected readonly pickerAnchor = signal<HTMLElement | null>(null);
    protected readonly keys = computed<string[]>(() => {
        const key = this.itemKey();
        return key === null ? [] : [key];
    });
    protected readonly canEdit = computed<boolean>(() => this.editable() && this.itemKey() !== null);
    protected readonly chips = computed<LabelChip[]>(() => {
        const key = this.itemKey();
        const ids = new Set(
            key === null ? this.pendingLabelIds() : (this.scope().itemsByKey().get(key)?.labelIds ?? [])
        );
        return this.scope()
            .rows()
            .filter((row) => ids.has(row.id))
            .map((row) => ({
                row,
                text: row.depth > 0 ? `/${row.name}` : row.name,
                tooltip: row.depth > 0 ? row.path : '',
            }));
    });
}
