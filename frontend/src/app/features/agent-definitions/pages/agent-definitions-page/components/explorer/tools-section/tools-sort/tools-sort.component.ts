import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import { Component, computed, inject, signal } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import { ToolSortOrder } from '../../../../../../../tools/models/tool-filter.model';
import {
    TOOLS_SORT_MENU_ITEMS,
    ToolsSortMenuComponent,
    ToolsSortMenuItem,
} from '../../../../../../../tools/pages/tools-list-page/components/tools-sort-menu/tools-sort-menu.component';
import { ExplorerToolsStore } from '../../../../../../services/explorer-tools-store.service';

/** "Type" is the default order (Python code, then built-in, then MCP), listed so the user can always go back to it. */
const SORT_ITEMS: readonly ToolsSortMenuItem[] = [{ value: 'default', label: 'Type' }, ...TOOLS_SORT_MENU_ITEMS];

/**
 * The Tools section header's sort button, next to the filter: the Tools page's sort menu with "Type" (the default
 * order) on top. Picking the active sort again goes back to the default order.
 */
@Component({
    selector: 'app-tools-sort',
    imports: [AppSvgIconComponent, MatTooltip, OverlayModule, ToolsSortMenuComponent],
    templateUrl: './tools-sort.component.html',
    styleUrls: ['./tools-sort.component.scss'],
})
export class ToolsSortComponent {
    protected readonly open = signal<boolean>(false);
    protected readonly tooltip = computed(() => {
        const sort = this.tools.sortOrder();
        const item = SORT_ITEMS.find((candidate) => candidate.value === sort);
        return item ? `Sort: ${item.label}` : 'Sort tools';
    });

    protected readonly sortItems = SORT_ITEMS;
    protected readonly tools = inject(ExplorerToolsStore);
    protected readonly positions: ConnectedPosition[] = [
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
        { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
    ];

    protected toggle(event: MouseEvent): void {
        event.stopPropagation();
        this.open.update((open) => !open);
    }

    protected select(sort: ToolSortOrder): void {
        this.open.set(false);
        this.tools.sortOrder.update((current) => (current === sort ? 'default' : sort));
    }
}
