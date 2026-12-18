import { Component, inject, output } from '@angular/core';
import { FetchErrorStateComponent } from '@shared/components';

import { LabelPickerComponent } from '../../../../../components/labels/label-picker.component';
import { BranchTreeNode, nodeKey } from '../../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import { ExplorerToolActionsService } from '../../../../../services/explorer-tool-actions.service';
import { ExplorerToolsStore } from '../../../../../services/explorer-tools-store.service';
import { ExportBarComponent } from '../export-bar/export-bar.component';
import { ExplorerTreeMenuEvent, ExplorerTreeMenuOpenEvent, TreeNodeComponent } from '../tree-node/tree-node.component';

/** The explorer's Tools section: one row per tool (custom, built-in, MCP), narrowed by the Filter tools popover. */
@Component({
    selector: 'app-tools-section',
    imports: [TreeNodeComponent, FetchErrorStateComponent, ExportBarComponent, LabelPickerComponent],
    templateUrl: './tools-section.component.html',
    styleUrls: ['./tools-section.component.scss'],
})
export class ToolsSectionComponent {
    readonly selectNode = output<BranchTreeNode>();
    readonly menuAction = output<ExplorerTreeMenuEvent>();
    readonly menuOpen = output<ExplorerTreeMenuOpenEvent>();

    protected readonly store = inject(AgentsPageStore);
    protected readonly tools = inject(ExplorerToolsStore);
    protected readonly toolActions = inject(ExplorerToolActionsService);
    protected readonly trackByKey = (_: number, node: BranchTreeNode) => nodeKey(node);

    constructor() {
        this.tools.load();
    }
}
