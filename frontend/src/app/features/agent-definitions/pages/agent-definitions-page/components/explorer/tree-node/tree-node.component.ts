import { ChangeDetectionStrategy, Component, computed, inject, input, OnInit, output, signal } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, CheckboxComponent } from '@shared/components';
import { DragHoverDirective, TooltipOnOverflowDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity } from '@shared/utils';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { StorageDragService } from '../../../../../../files/services/storage-drag.service';
import { ExplorerSelection } from '../../../../../models/explorer.model';
import { BranchTreeNode, nodeKey } from '../../../../../models/tree-node.model';
import { AgentDragService } from '../../../../../services/agent-drag.service';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import { SurfaceDragService } from '../../../../../services/surface-drag.service';
import {
    ExplorerMenuItem,
    ExplorerMenuPosition,
    ExplorerMenuSubject,
} from '../explorer-context-menu/explorer-menu.model';
import { isTreeNodeMenuItemAllowed, menuPositionFromClick, treeNodeMenuItems } from '../explorer-menu.util';

export interface ExplorerTreeMenuEvent {
    node: ExplorerMenuSubject;
    action: string;
    /**
     * The row's ⋮ button that opened the menu — where a dialog opened from the menu returns focus.
     * It stays focusable while hidden (`.row__hover-actions` is only transparent), so focus can return to it.
     */
    trigger: HTMLElement;
}

export interface ExplorerTreeMenuOpenEvent {
    node: ExplorerMenuSubject;
    items: ExplorerMenuItem[];
    position: ExplorerMenuPosition;
    trigger: HTMLElement;
}

export interface ExplorerTreeAttachSurfaceEvent {
    agentId: number;
    surfaceId: number;
}

@Component({
    selector: 'app-tree-node',
    imports: [AppSvgIconComponent, CheckboxComponent, DragHoverDirective, MatTooltipModule, TooltipOnOverflowDirective],
    templateUrl: './tree-node.component.html',
    styleUrls: ['./tree-node.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TreeNodeComponent implements OnInit {
    private readonly storageDrag = inject(StorageDragService);
    private readonly surfaceDrag = inject(SurfaceDragService);
    private readonly agentDrag = inject(AgentDragService);
    private readonly permissionService = inject(PermissionsService);
    private readonly store = inject(AgentsPageStore);

    node = input.required<BranchTreeNode>();
    depth = input(0);
    selected = input<ExplorerSelection>({ kind: null, id: null });

    selectNode = output<BranchTreeNode>();
    menuAction = output<ExplorerTreeMenuEvent>();
    menuOpen = output<ExplorerTreeMenuOpenEvent>();
    attachSurface = output<ExplorerTreeAttachSurfaceEvent>();

    readonly expanded = signal(false);
    readonly hovered = signal(false);

    ngOnInit(): void {
        const n = this.node();
        if (n.kind === 'group') this.expanded.set(!!n.defaultExpanded);
        else if (n.kind === 'agent') this.expanded.set(false);
    }

    readonly trackByKey = (_: number, n: BranchTreeNode) => nodeKey(n);

    readonly isSelected = computed(() => {
        const n = this.node();
        const sel = this.selected();
        if (n.kind === 'surface') {
            return (
                sel.kind === 'surface' &&
                sel.id === n.surfaceId &&
                (sel.ownerAgentId ?? null) === (n.ownerAgentId ?? null)
            );
        }
        if (n.kind === 'agent') {
            return sel.kind === 'agent' && sel.id === n.agentId && sel.focus === 'all';
        }
        if (n.kind === 'agent-doc') {
            return sel.kind === 'agent-doc' && sel.id === n.agentId && sel.instructionIndex === n.instructionIndex;
        }
        if (n.kind === 'group') {
            const match = /^agent:(\d+):(instructions|surfaces)$/.exec(n.id);
            return match != null && sel.kind === 'agent' && sel.id === Number(match[1]) && sel.focus === match[2];
        }
        return false;
    });

    readonly hasChildren = computed(() => {
        const n = this.node();
        return (n.kind === 'group' && n.children.length > 0) || (n.kind === 'agent' && n.children.length > 0);
    });

    /**
     * True when the current selection is a DESCENDANT of this node (not the node
     * itself). Used to force this node open so the selected descendant — e.g. an
     * instruction doc opened from the agent's Instructions list — is revealed.
     */
    readonly containsSelection = computed(() => {
        const n = this.node();
        const sel = this.selected();
        if (n.kind !== 'agent' && n.kind !== 'group') return false;
        return n.children.some((c) => this.nodeMatchesSelection(c, sel));
    });

    /** Force-open while a descendant is selected so it stays revealed in the tree. */
    readonly isExpanded = computed(() => this.expanded() || this.containsSelection());

    private nodeMatchesSelection(node: BranchTreeNode, sel: ExplorerSelection): boolean {
        switch (node.kind) {
            case 'agent':
                return (sel.kind === 'agent' && sel.id === node.agentId) || this.hasSelectedDescendant(node, sel);
            case 'group':
                return this.hasSelectedDescendant(node, sel);
            case 'agent-doc':
                return (
                    sel.kind === 'agent-doc' &&
                    sel.id === node.agentId &&
                    sel.instructionIndex === node.instructionIndex
                );
            case 'surface':
                return (
                    sel.kind === 'surface' &&
                    sel.id === node.surfaceId &&
                    (sel.ownerAgentId ?? null) === (node.ownerAgentId ?? null)
                );
        }
    }

    private hasSelectedDescendant(node: BranchTreeNode, sel: ExplorerSelection): boolean {
        if (node.kind !== 'agent' && node.kind !== 'group') return false;
        return node.children.some((c) => this.nodeMatchesSelection(c, sel));
    }

    readonly childIndent = computed(() => this.depth() + 1);

    private readonly hoverMenuItems = computed(() => {
        const node = this.node();
        const surfaces = this.store.surfaces();
        const agents = this.store.agents();
        return treeNodeMenuItems(node).filter((item) =>
            isTreeNodeMenuItemAllowed(node, item, surfaces, this.permissionService, agents)
        );
    });

    readonly showHoverMenu = computed(() => this.hoverMenuItems().length > 0);

    toggle(): void {
        this.expanded.set(!this.expanded());
    }

    readonly showExportCheckbox = computed(() => this.node().kind === 'agent' && this.store.agentExportMode());

    readonly isExportChecked = computed(() => {
        const n = this.node();
        return n.kind === 'agent' && this.store.selectedAgentIds().has(n.agentId);
    });

    onExportCheckboxChange(): void {
        const n = this.node();
        if (n.kind === 'agent') this.store.toggleAgentSelection(n.agentId);
    }

    onRowClick(): void {
        if (this.showExportCheckbox()) {
            this.onExportCheckboxChange();
            return;
        }
        this.selectNode.emit(this.node());
    }

    /** Right/Left arrows on the focused name expand/collapse the row; Enter/Space click the name, which selects the row. */
    onNameKeydown(event: KeyboardEvent): void {
        if (event.key === 'ArrowRight' && this.hasChildren() && !this.isExpanded()) {
            event.preventDefault();
            this.expanded.set(true);
        } else if (event.key === 'ArrowLeft' && this.hasChildren() && this.expanded()) {
            event.preventDefault();
            this.expanded.set(false);
        }
    }

    /** While a storage item or shared surface is dragged over a row: reveal children and show the node in the preview. */
    onRowDragHover(): void {
        const n = this.node();
        if (this.storageDrag.isDragging()) {
            if ((n.kind === 'agent' || n.kind === 'group') && !this.expanded()) {
                this.expanded.set(true);
            }
            this.selectNode.emit(n);
            return;
        }
        if (!this.surfaceDrag.isDragging()) return;
        if (n.kind !== 'agent' && n.kind !== 'group') return;
        if (!this.expanded()) this.expanded.set(true);
        this.selectNode.emit(n);
    }

    // ---- shared surface drag & drop ----
    readonly surfaceDropActive = signal<boolean>(false);

    readonly isDraggableSurface = computed(() => {
        const n = this.node();
        return n.kind === 'surface' && n.ownerAgentId == null;
    });

    onSurfaceDragStart(event: DragEvent): void {
        const n = this.node();
        if (n.kind !== 'surface' || n.ownerAgentId != null) {
            event.preventDefault();
            return;
        }
        if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = 'copy';
            event.dataTransfer.setData('text/plain', n.label);
        }
        this.surfaceDrag.start({ id: n.surfaceId, name: n.label });
    }

    onSurfaceDragEnd(): void {
        this.surfaceDrag.end();
    }

    // ---- agent drag & drop (onto a group block, see ExplorerGroupBlockComponent) ----
    readonly isDraggableAgent = computed(() => {
        const node = this.node();
        if (node.kind !== 'agent' || this.store.agentExportMode()) return false;
        const agent = this.store.agents().find((candidate) => candidate.id === node.agentId);
        return canOnEntity(agent ?? {}, ActionCode.Update, this.permissionService, ResourceCode.Agents);
    });

    onAgentDragStart(event: DragEvent): void {
        const n = this.node();
        if (n.kind !== 'agent') return;
        if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.setData('text/plain', n.label);
        }
        this.agentDrag.start({ id: n.agentId, name: n.label });
    }

    onAgentDragEnd(): void {
        this.agentDrag.end();
    }

    private dropAgentId(): number | null {
        const n = this.node();
        if (n.kind === 'agent') return n.agentId;
        if (n.kind === 'group') {
            const match = /^agent:(\d+):surfaces$/.exec(n.id);
            return match ? Number(match[1]) : null;
        }
        return null;
    }

    onSurfaceDragOver(event: DragEvent): void {
        if (!this.surfaceDrag.isDragging() || this.dropAgentId() == null) return;
        event.preventDefault();
        event.stopPropagation();
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
        this.surfaceDropActive.set(true);
    }

    onSurfaceDragLeave(event: DragEvent): void {
        const host = event.currentTarget as HTMLElement;
        const related = event.relatedTarget as Node | null;
        if (related && host.contains(related)) return;
        this.surfaceDropActive.set(false);
    }

    onSurfaceDrop(event: DragEvent): void {
        this.surfaceDropActive.set(false);
        const agentId = this.dropAgentId();
        const dragged = this.surfaceDrag.dragged();
        if (agentId == null || !dragged) return;
        event.preventDefault();
        event.stopPropagation();
        this.surfaceDrag.end();
        this.attachSurface.emit({ agentId, surfaceId: dragged.id });
    }

    onChildAttachSurface(event: ExplorerTreeAttachSurfaceEvent): void {
        this.attachSurface.emit(event);
    }

    onChevron(event: Event): void {
        event.stopPropagation();
        this.toggle();
    }

    onChildSelect(node: BranchTreeNode): void {
        this.selectNode.emit(node);
    }

    onChildMenuAction(event: ExplorerTreeMenuEvent): void {
        this.menuAction.emit(event);
    }

    onChildMenuOpen(event: ExplorerTreeMenuOpenEvent): void {
        this.menuOpen.emit(event);
    }

    onMouseEnter(): void {
        this.hovered.set(true);
    }

    onMouseLeave(): void {
        this.hovered.set(false);
    }

    onMenuClick(event: MouseEvent): void {
        event.stopPropagation();
        const items = this.hoverMenuItems();
        if (!items.length) return;
        this.menuOpen.emit({
            node: this.node(),
            items,
            position: menuPositionFromClick(event),
            trigger: event.currentTarget as HTMLElement,
        });
    }
}
