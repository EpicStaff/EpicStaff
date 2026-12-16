import { CdkDragDrop, DragDropModule } from '@angular/cdk/drag-drop';
import { ChangeDetectionStrategy, Component, computed, effect, input, output, signal, viewChild } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, DynamicTableComponent } from '@shared/components';

import { CREATE_TOOL_TOUR_ANCHORS } from '../../../../../../features/create-tool-tour/create-tool-tour-anchors';
import { TableColumnDef, TableRow } from '../../../../../../shared/components/dynamic-table/dynamic-table.models';
import { SelectItem } from '../../../../../../shared/components/select/select.component';
import {
    createCellExtraValidators,
    VALUE_EDITOR_COLUMN_DEFS,
    VariableInputType,
    VariableSectionConfig,
} from '../../parameters';

export type VariableSectionMode = 'rows' | 'array-values';

@Component({
    selector: 'app-variable-section',
    imports: [AppSvgIconComponent, DynamicTableComponent, DragDropModule, MatTooltipModule],
    templateUrl: './variable-section.component.html',
    styleUrls: ['./variable-section.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class VariableSectionComponent {
    config = input.required<VariableSectionConfig>();
    initialRows = input<Record<string, unknown>[]>([]);
    externalDuplicates = input<Map<string, Set<string>> | null>(null);

    rowDropListId = input<string | null>(null);
    rowDropListConnectedTo = input<string[]>([]);
    rowSyncRevision = input<number>(0);

    /** Forwarded straight to `app-dynamic-table.getCellTourAnchor`. See the table's input for the contract. */
    getCellTourAnchor = input<((row: TableRow, colKey: string, rowIndex: number) => string | null) | null>(null);

    /** Forwarded to `app-dynamic-table.getCellDropdownTourAnchor`. */
    getCellDropdownTourAnchor = input<((row: TableRow, colKey: string, rowIndex: number) => string | null) | null>(
        null
    );

    /** Forwarded to `app-dynamic-table.getCellOptionTourAnchor`. */
    getCellOptionTourAnchor = input<
        ((row: TableRow, colKey: string, item: SelectItem, rowIndex: number) => string | null) | null
    >(null);

    mode = input<VariableSectionMode>('rows');
    readOnly = input<boolean>(false);

    /** Overrides the computed section-header + add-button anchor. Used by the drilled view of the parameters table. */
    addButtonTourAnchorOverride = input<string | null>(null);

    rowsChange = output<Record<string, unknown>[]>();
    navigateRow = output<{ row: TableRow; rowIndex: number; sectionType: VariableInputType }>();
    crossListDrop = output<CdkDragDrop<unknown[]>>();

    private tableRef = viewChild<DynamicTableComponent>('table');
    readonly rows = signal<Record<string, unknown>[]>([]);

    readonly cellExtraValidators = computed(() => createCellExtraValidators(this.config().inputType));

    readonly isArrayValuesMode = computed(() => this.mode() === 'array-values');

    private readonly indexRevision = signal(0);
    readonly effectiveRowSyncRevision = computed(() => this.rowSyncRevision() + this.indexRevision());

    /** `data-tour` anchor on the section header, so the Create Tool tour can spotlight each section by its input type. */
    readonly sectionHeaderTourAnchor = computed<string | null>(() => {
        // The anchor goes on the top-level section header only — drilled-in views reuse the same component in
        // array-values mode, which is not part of the tour.
        if (this.isArrayValuesMode()) return null;
        switch (this.config().inputType) {
            case 'user_input':
                return CREATE_TOOL_TOUR_ANCHORS.userInputSection;
            case 'agent_input':
                return CREATE_TOOL_TOUR_ANCHORS.agentInputSection;
            case 'mixed':
                return CREATE_TOOL_TOUR_ANCHORS.mixedSection;
        }
    });

    /** `data-tour` anchor on the user-input section's add-row button. Null for other sections. */
    readonly sectionAddButtonTourAnchor = computed<string | null>(() => {
        const override = this.addButtonTourAnchorOverride();
        if (override) return override;
        if (this.isArrayValuesMode()) return null;
        return this.config().inputType === 'user_input' ? CREATE_TOOL_TOUR_ANCHORS.userInputAddButton : null;
    });

    readonly effectiveColumnDefs = computed<TableColumnDef[]>(() => {
        const base = this.config().columnDefs;
        return this.isArrayValuesMode() ? [...VALUE_EDITOR_COLUMN_DEFS] : [...base];
    });

    readonly isNavigableRow = (row: TableRow): boolean => {
        const t = row.data['type'];
        return t === 'object' || t === 'array';
    };

    /** "3 fields" / "1 item" once an object or array has children; "Define fields" / "Define items" before. */
    readonly navigateCellLabel = (row: TableRow): { text: string; isEmpty: boolean } => {
        const noun = row.data['type'] === 'array' ? 'item' : 'field';
        const children = row.data['children'];
        const count = Array.isArray(children) ? children.length : 0;
        if (count === 0 && !this.readOnly()) {
            return { text: `Define ${noun}s`, isEmpty: true };
        }
        return { text: `${count} ${noun}${count === 1 ? '' : 's'}`, isEmpty: false };
    };

    readonly isCellDisabled = (row: TableRow, colKey: string): boolean => {
        if (this.readOnly()) {
            return true;
        }
        if (this.isArrayValuesMode() && colKey === 'name') {
            return true;
        }
        if (colKey === 'default_value') {
            const t = row.data['type'];
            return t === 'object' || t === 'array';
        }
        return false;
    };

    constructor() {
        effect(() => {
            const nextRows = this.initialRows();
            this.rows.set([...nextRows]);
        });
    }

    addRow(): void {
        this.tableRef()?.addRow();
    }

    onCrossListDrop(event: CdkDragDrop<unknown[]>): void {
        this.crossListDrop.emit(event);
    }

    onEmptySectionDropEnter(): void {
        this.tableRef()?.onEmptyDropEnter();
    }

    onEmptySectionDropExit(): void {
        this.tableRef()?.onEmptyDropExit();
    }

    onRowsChange(rows: Record<string, unknown>[]): void {
        if (this.isArrayValuesMode()) {
            const structuralChange = rows.some((r, i) => String(r['name'] ?? '') !== String(i));
            const reindexed = structuralChange ? rows.map((r, i) => ({ ...r, name: String(i) })) : rows;
            this.rows.set(reindexed);
            if (structuralChange) {
                this.indexRevision.update((n) => n + 1);
            }
            this.rowsChange.emit(reindexed);
            return;
        }
        this.rows.set(rows);
        this.rowsChange.emit(rows);
    }

    validate(): void {
        this.tableRef()?.touchAll();
    }

    isValid(): boolean {
        const table = this.tableRef();
        return table ? table.isValid() : true;
    }

    onNavigate(event: { row: TableRow; rowIndex: number }): void {
        this.navigateRow.emit({ ...event, sectionType: this.config().inputType });
    }
}
