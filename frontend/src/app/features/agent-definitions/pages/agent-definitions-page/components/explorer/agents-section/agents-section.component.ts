import { ChangeDetectionStrategy, Component, inject, output } from '@angular/core';
import { FetchErrorStateComponent } from '@shared/components';

import { LabelPickerComponent } from '../../../../../components/labels/label-picker.component';
import { BranchTreeNode, nodeKey } from '../../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import { ExportBarComponent } from '../export-bar/export-bar.component';
import {
    ExplorerTreeAttachSurfaceEvent,
    ExplorerTreeMenuEvent,
    ExplorerTreeMenuOpenEvent,
    TreeNodeComponent,
} from '../tree-node/tree-node.component';

/** The explorer's Agents section: one row per agent, narrowed by the label filter and the search. */
@Component({
    selector: 'app-agents-section',
    imports: [TreeNodeComponent, FetchErrorStateComponent, ExportBarComponent, LabelPickerComponent],
    templateUrl: './agents-section.component.html',
    styleUrls: ['./agents-section.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AgentsSectionComponent {
    selectNode = output<BranchTreeNode>();
    menuAction = output<ExplorerTreeMenuEvent>();
    menuOpen = output<ExplorerTreeMenuOpenEvent>();
    attachSurface = output<ExplorerTreeAttachSurfaceEvent>();

    readonly trackByKey = (_: number, n: BranchTreeNode) => nodeKey(n);

    protected readonly store: AgentsPageStore = inject(AgentsPageStore);

    onSelect(node: BranchTreeNode): void {
        this.selectNode.emit(node);
    }

    onMenuAction(event: ExplorerTreeMenuEvent): void {
        this.menuAction.emit(event);
    }

    onMenuOpen(event: ExplorerTreeMenuOpenEvent): void {
        this.menuOpen.emit(event);
    }

    onAttachSurface(event: ExplorerTreeAttachSurfaceEvent): void {
        this.attachSurface.emit(event);
    }
}
