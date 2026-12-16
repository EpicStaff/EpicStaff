import { CdkTrapFocus } from '@angular/cdk/a11y';
import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';

import { ToolSortOrder } from '../../../../models/tool-filter.model';

export interface ToolsSortMenuItem {
    readonly value: ToolSortOrder;
    readonly label: string;
}

export const TOOLS_SORT_MENU_ITEMS: readonly ToolsSortMenuItem[] = [
    { value: 'last_modified', label: 'Last modified' },
    { value: 'name_asc', label: 'Name A to Z' },
    { value: 'name_desc', label: 'Name Z to A' },
    { value: 'most_used', label: 'Most Used' },
    { value: 'unused_first', label: 'Unused First' },
];

@Component({
    selector: 'app-tools-sort-menu',
    imports: [CdkTrapFocus, MatTooltip],
    templateUrl: './tools-sort-menu.component.html',
    styleUrls: ['./tools-sort-menu.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ToolsSortMenuComponent {
    public readonly activeSort = input<ToolSortOrder>('default');
    /** The options in menu order; a host can add its own (the Agents page puts "Type" first). */
    public readonly items = input<readonly ToolsSortMenuItem[]>(TOOLS_SORT_MENU_ITEMS);
    public readonly sortSelected = output<ToolSortOrder>();

    public onSelect(value: ToolSortOrder): void {
        this.sortSelected.emit(value);
    }
}
