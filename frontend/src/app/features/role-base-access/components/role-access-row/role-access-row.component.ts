import { Component, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, CheckboxComponent } from '@shared/components';
import { ActionCode } from '@shared/models';

/** What one action cell of a row shows. */
export type RoleAccessCellState = 'on' | 'off' | 'some' | 'absent';

export interface RoleAccessCell {
    action: ActionCode;
    /** 'absent': the row cannot hold the action; the cell shows the dash and no checkbox. 'some': indeterminate. */
    state: RoleAccessCellState;
    disabled: boolean;
    /** Text for the checkbox's hover; null keeps the checkbox's own label hover. A cell without a checkbox shows it as
     *  the cell's own hover. */
    tooltip: string | null;
    ariaLabel: string;
    /** Value of the checkbox's `data-test` attribute; the e2e suite finds cells by `role-permission-<type>-<action>`. */
    testId?: string | null;
    /** Draws the existing yellow "recommended" border on the checkbox (class `recommended`, as before). */
    recommended?: boolean;
}

export type RoleAccessRowKind = 'resource' | 'default' | 'item';

/**
 * One row of the role editor's permission table, at every level: a resource type, its future permissions, or one item.
 * Every row has the same columns (`--perm-row-grid`, set by the permissions table), so the vertical lines run through
 * all levels. Presentational: the owner builds the cells and decides what a toggle or a reset does.
 */
@Component({
    selector: 'app-role-access-row',
    imports: [AppSvgIconComponent, CheckboxComponent, MatTooltip],
    templateUrl: './role-access-row.component.html',
    styleUrls: ['./role-access-row.component.scss'],
    host: { '[attr.data-kind]': 'kind()' },
})
export class RoleAccessRowComponent {
    /** One cell per catalog action, in catalog order: every row at every level has the same columns. */
    readonly cells = input.required<readonly RoleAccessCell[]>();
    /** 'default' draws the row as the table's existing "BULK SELECT" control row. */
    readonly kind = input<RoleAccessRowKind>('item');
    /** Hides every checkbox that is off and makes the rest inert (the read-only role view). */
    readonly readonly = input(false);
    /** Shows the reset icon in the last column; the column is always there, with or without the icon. An owner with its
     *  own reset control (the row for future items' "Reset all") projects it there with the `rowReset` attribute. */
    readonly resettable = input(false);
    /** aria-label and hover of the reset icon, e.g. 'Reset Payroll to the future flow permissions.'; set by every
     *  owner of a resettable row. */
    readonly resetLabel = input('');
    /** Not null: the reset icon opens a menu (a folder with rules inside), open or not. */
    readonly resetMenuOpen = input<boolean | null>(null);
    /** The name cell answers a mouse click with `nameClick` and shows the pointer (a folder that opens on a click). */
    readonly nameClickable = input(false);

    readonly cellToggle = output<{ action: ActionCode; on: boolean }>();
    /** The reset icon was clicked. The owner decides what happens (a reset at once, or the folder menu). */
    readonly resetClick = output<HTMLElement>();
    /** A mouse click in a clickable name cell outside its own controls (the owner's buttons there keep their own
     *  click). A shortcut only: the name cell is no tab stop, so the owner keeps a keyboard control for the same action. */
    readonly nameClick = output<void>();

    /**
     * The box keeps showing the cell's state until the owner's change comes back through `cells`: a click on a "-"
     * box makes the browser tick it, and a binding that did not change would not set it back.
     */
    protected onToggle(cell: RoleAccessCell, box: CheckboxComponent, on: boolean): void {
        box.checked.set(cell.state === 'on');
        this.cellToggle.emit({ action: cell.action, on });
    }

    protected onNameClick(event: MouseEvent): void {
        if (!this.nameClickable()) return;
        if (event.target instanceof Element && event.target.closest('button, a, input')) return;
        this.nameClick.emit();
    }
}
