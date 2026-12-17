import { ChangeDetectionStrategy, Component, computed, inject, input, OnInit, output, signal } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, CheckboxComponent } from '@shared/components';
import { DragHoverDirective, TooltipOnOverflowDirective } from '@shared/directives';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ToolCardIcon } from '../../../../../../tools/pages/tools-list-page/components/tool-card/tool-card.model';
import { ExplorerSelection } from '../../../../../models/explorer.model';
import { BranchGroupNode, BranchToolNode, BranchTreeNode, nodeKey } from '../../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import { ExplorerToolActionsService } from '../../../../../services/explorer-tool-actions.service';
import { ExplorerToolsStore, toolKey } from '../../../../../services/explorer-tools-store.service';
import { SurfaceDragService } from '../../../../../services/surface-drag.service';
import { ToolDragService } from '../../../../../services/tool-drag.service';
import { ExplorerMultiSelection } from '../../../../../utils/explorer-multi-selection';
import {
    ExplorerMenuItem,
    ExplorerMenuPosition,
    ExplorerMenuSubject,
} from '../explorer-context-menu/explorer-menu.model';
import {
    isTreeNodeMenuItemAllowed,
    menuPositionFromClick,
    toolRowMenuItems,
    treeNodeMenuItems,
} from '../explorer-menu.util';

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

/** The agent's Instructions and Surfaces folders open the agent on that part; other folders only group rows. */
function hasOwnView(node: BranchGroupNode): boolean {
    return /^agent:\d+:(instructions|surfaces)$/.test(node.id);
}

@Component({
    selector: 'app-tree-node',
    imports: [AppSvgIconComponent, CheckboxComponent, DragHoverDirective, MatTooltipModule, TooltipOnOverflowDirective],
    templateUrl: './tree-node.component.html',
    styleUrls: ['./tree-node.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TreeNodeComponent implements OnInit {
    private readonly surfaceDrag = inject(SurfaceDragService);
    private readonly permissionService = inject(PermissionsService);
    private readonly store = inject(AgentsPageStore);
    private readonly toolDrag = inject(ToolDragService);
    protected readonly toolsStore = inject(ExplorerToolsStore);
    private readonly toolActions = inject(ExplorerToolActionsService);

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
    protected readonly toolIcons = ToolCardIcon;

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
        if (n.kind === 'tool') return this.nodeMatchesSelection(n, sel);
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

    /** A tool row's labels, for its tooltip ("Labels: …"); empty without labels. */
    protected readonly toolLabelNames = computed<string>(() => {
        const n = this.node();
        if (n.kind !== 'tool') return '';
        const rows = this.toolsStore.labels.rowsById();
        const paths = (this.toolsStore.findTool(n.toolKind, n.toolId)?.labelIds ?? [])
            .map((id) => rows.get(id)?.path)
            .filter((path) => path !== undefined);
        return paths.length ? `Labels: ${paths.join(', ')}` : '';
    });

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
            case 'tool':
                return sel.kind === 'tool' && sel.toolKind === node.toolKind && sel.id === node.toolId;
        }
    }

    private hasSelectedDescendant(node: BranchTreeNode, sel: ExplorerSelection): boolean {
        if (node.kind !== 'agent' && node.kind !== 'group') return false;
        return node.children.some((c) => this.nodeMatchesSelection(c, sel));
    }

    readonly childIndent = computed(() => this.depth() + 1);

    private readonly hoverMenuItems = computed(() => {
        const node = this.node();
        if (node.kind === 'tool') return this.toolsStore.readOnly() ? [] : this.toolMenuItems(node);

        const surfaces = this.store.surfaces();
        return treeNodeMenuItems(node).filter((item) =>
            isTreeNodeMenuItemAllowed(node, item, surfaces, this.permissionService)
        );
    });

    readonly showHoverMenu = computed(() => this.hoverMenuItems().length > 0);

    toggle(): void {
        this.expanded.set(!this.expanded());
    }

    /** In its section's export mode; a built-in tool cannot be ticked. */
    readonly showExportCheckbox = computed(() => {
        const n = this.node();
        if (n.kind === 'tool') return !n.builtIn && this.toolsStore.exportMode();
        return n.kind === 'agent' && this.store.agentExportMode();
    });

    readonly isExportChecked = computed(() => {
        const n = this.node();
        if (n.kind === 'tool') return this.toolsStore.exportTicks.has(toolKey(n.toolKind, n.toolId));
        return n.kind === 'agent' && this.store.selectedAgentIds().has(n.agentId);
    });

    onExportCheckboxChange(): void {
        const n = this.node();
        if (n.kind === 'agent') this.store.toggleAgentSelection(n.agentId);
        else if (n.kind === 'tool') this.toolsStore.exportTicks.toggle(toolKey(n.toolKind, n.toolId));
    }

    /**
     * A folder with no view of its own opens or closes. A row with a view
     * (an agent, its Instructions or Surfaces, a surface, a tool) opens that view and expands its children; only the
     * chevron collapses it.
     */
    onRowClick(event?: MouseEvent): void {
        if (this.showExportCheckbox()) {
            this.onExportCheckboxChange();
            return;
        }
        const n = this.node();
        // Agents and shared surfaces multi-select like tools: Ctrl/Cmd + click toggles, Shift + click selects a range,
        // neither opens a view; a plain click clears the selection.
        const row = this.multiSelectionRow(n);
        if (row && event) {
            if (event.ctrlKey || event.metaKey) {
                row.selection.toggle(row.key);
                return;
            }
            if (event.shiftKey) {
                row.selection.selectRangeTo(row.key);
                return;
            }
            row.selection.clear(row.key);
        }
        if (n.kind === 'group' && !hasOwnView(n)) {
            this.toggle();
            return;
        }
        if (this.hasChildren()) this.expanded.set(true);
        this.selectNode.emit(n);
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

    /** While a shared surface is dragged over a row: reveal children and show the node in the preview. */
    onRowDragHover(): void {
        const n = this.node();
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

    /** Takes part in a section's multi-selection: a click on it is not a click "elsewhere" (see the page). */
    protected readonly isMultiSelectable = computed(() => {
        const n = this.node();
        return n.kind === 'tool' || this.multiSelectionRow(n) !== null;
    });

    /** In its section's multi-selection (Ctrl/Cmd + click, Shift + click), wherever the item is shown. */
    protected readonly isMultiSelected = computed(() => {
        const n = this.node();
        if (n.kind === 'tool') return this.toolsStore.isMultiSelected(n.toolKind, n.toolId);
        const row = this.multiSelectionRow(n);
        return row !== null && row.selection.keys().has(row.key);
    });

    /**
     * Ctrl/Cmd + click toggles the tool in the multi-selection and Shift + click selects the range from the last
     * clicked tool, like the storage tree; neither opens a view. A plain click clears the selection and opens the tool.
     * In export mode any click only ticks the tool, and a built-in one ignores it.
     */
    onToolRowClick(event: MouseEvent): void {
        const n = this.node();
        if (n.kind !== 'tool') return;
        if (this.toolsStore.exportMode()) {
            if (!n.builtIn) this.onExportCheckboxChange();
            return;
        }
        if (event.ctrlKey || event.metaKey) {
            this.toolsStore.toggleMultiSelected(n.toolKind, n.toolId);
            return;
        }
        if (event.shiftKey) {
            this.toolsStore.selectRangeTo(n.toolKind, n.toolId);
            return;
        }
        this.toolsStore.clearMultiSelection(n.toolKind, n.toolId);
        this.onRowClick();
    }

    // ---- tool drag: a tool row (or the multi-selection) onto a surface card ----
    onToolDragStart(event: DragEvent): void {
        const n = this.node();
        if (n.kind !== 'tool') return;
        const tools = this.toolsStore.dragSetFor(n.toolKind, n.toolId);
        if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = 'copy';
            event.dataTransfer.setData('text/plain', tools.map((tool) => tool.name).join(', '));
        }
        const grabbed = {
            kind: n.toolKind,
            id: n.toolId,
            name: n.label,
            description: n.description,
            builtIn: n.builtIn,
        };
        this.toolDrag.start(grabbed, tools.length ? tools : [grabbed]);
    }

    onToolDragEnd(): void {
        this.toolDrag.end();
    }

    /** The section multi-selection an agent or shared-surface row belongs to, and its key there. */
    private multiSelectionRow(n: BranchTreeNode): { selection: ExplorerMultiSelection; key: string } | null {
        if (n.kind === 'agent') return { selection: this.store.agentMultiSelection, key: `agent:${n.agentId}` };
        if (n.kind === 'surface' && n.ownerAgentId == null) {
            return { selection: this.store.surfaceMultiSelection, key: `surface:${n.surfaceId}` };
        }
        return null;
    }

    private toolMenuItems(n: BranchToolNode): ExplorerMenuItem[] {
        const tool = this.toolsStore.findTool(n.toolKind, n.toolId);
        if (!tool) return [];
        const dto = tool.pythonTool ?? tool.mcpTool;
        const copyBlocked = dto ? this.toolActions.copyBlockedReason(n.toolKind, dto) !== null : false;
        return toolRowMenuItems({ builtIn: tool.builtIn, copyBlocked }).filter((item) =>
            this.permissionService.can(item.resource, item.action)
        );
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
