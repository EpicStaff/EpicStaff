import { Component, inject } from '@angular/core';
import { AppSvgIconComponent } from '@shared/components';

import { CustomToolsPort } from '../../../tools/pages/tools-list-page/components/tools-list/custom-tools.port';
import { McpToolsPort } from '../../../tools/pages/tools-list-page/components/tools-list/mcp-tools.port';
import { ExplorerSelectionClearingDirective } from '../../pages/agent-definitions-page/components/explorer/explorer-selection-clearing.directive';
import { ToolsFilterComponent } from '../../pages/agent-definitions-page/components/explorer/tools-section/tools-filter/tools-filter.component';
import { ToolsSectionComponent } from '../../pages/agent-definitions-page/components/explorer/tools-section/tools-section.component';
import { ToolsSortComponent } from '../../pages/agent-definitions-page/components/explorer/tools-section/tools-sort/tools-sort.component';
import { TreeSearchComponent } from '../../pages/agent-definitions-page/components/explorer/tree-search/tree-search.component';
import { AgentsPageStore } from '../../services/agents-page-store.service';
import { ExplorerToolActionsService } from '../../services/explorer-tool-actions.service';
import { ExplorerToolsStore } from '../../services/explorer-tools-store.service';
import { SurfaceCatalogsStore } from '../../services/surface-catalogs-store.service';

/**
 * The Agents page explorer's Tools section, browse-only, for use outside the Agents page (e.g. next to surface cards
 * in the flow editor). Search, the Tools filter and sort, multi-select and dragging tools onto an `app-surface-card`
 * work; every action (create, rename, delete, labels, import, menus) is hidden, and clicking a row opens nothing.
 *
 * Self-contained: it provides its own explorer state, so it needs nothing from the host besides the app's root
 * services. Drags travel through the root `ToolDragService`, which `app-surface-card` reads.
 */
@Component({
    selector: 'app-explorer-browser',
    imports: [
        AppSvgIconComponent,
        ExplorerSelectionClearingDirective,
        ToolsFilterComponent,
        ToolsSectionComponent,
        ToolsSortComponent,
        TreeSearchComponent,
    ],
    templateUrl: './explorer-browser.component.html',
    styleUrls: ['./explorer-browser.component.scss'],
    providers: [
        AgentsPageStore,
        ExplorerToolsStore,
        ExplorerToolActionsService,
        CustomToolsPort,
        McpToolsPort,
        SurfaceCatalogsStore,
    ],
})
export class ExplorerBrowserComponent {
    protected readonly store = inject(AgentsPageStore);

    constructor() {
        inject(ExplorerToolsStore).readOnly.set(true);
    }
}
