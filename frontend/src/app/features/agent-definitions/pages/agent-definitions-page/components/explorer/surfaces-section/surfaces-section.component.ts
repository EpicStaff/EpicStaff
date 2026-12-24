import { ChangeDetectionStrategy, Component, inject, output } from '@angular/core';
import { FetchErrorStateComponent } from '@shared/components';

import { LabelPickerComponent } from '../../../../../components/labels/label-picker.component';
import { BranchTreeNode, nodeKey } from '../../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import {
    ExplorerTreeAttachSurfaceEvent,
    ExplorerTreeMenuEvent,
    ExplorerTreeMenuOpenEvent,
    TreeNodeComponent,
} from '../tree-node/tree-node.component';

/** The explorer's Shared Surfaces section: one row per shared surface, narrowed by the label filter and the search. */
@Component({
    selector: 'app-surfaces-section',
    imports: [TreeNodeComponent, FetchErrorStateComponent, LabelPickerComponent],
    templateUrl: './surfaces-section.component.html',
    styleUrls: ['./surfaces-section.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SurfacesSectionComponent {
    protected readonly store: AgentsPageStore = inject(AgentsPageStore);

    selectNode = output<BranchTreeNode>();
    menuAction = output<ExplorerTreeMenuEvent>();
    menuOpen = output<ExplorerTreeMenuOpenEvent>();
    attachSurface = output<ExplorerTreeAttachSurfaceEvent>();

    readonly trackByKey = (_: number, n: BranchTreeNode) => nodeKey(n);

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
