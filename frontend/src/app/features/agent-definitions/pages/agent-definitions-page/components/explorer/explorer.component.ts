import { CdkTrapFocus } from '@angular/cdk/a11y';
import {
    afterRenderEffect,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    HostBinding,
    inject,
    output,
    Signal,
    signal,
} from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, SectionHeaderComponent, SidebarToggleButtonComponent } from '@shared/components';
import { DragHoverDirective, ResizableSectionDirective, ResizableSidebarDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { SectionHeightService, SidebarWidthService } from '@shared/services';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { CREATE_AGENT_TOUR_ANCHORS } from '../../../../../create-agent-tour/create-agent-tour-anchors';
import { CreateCustomToolTourActions } from '../../../../../create-tool-tour/create-tool-tour-actions.service';
import { CREATE_TOOL_TOUR_ANCHORS } from '../../../../../create-tool-tour/create-tool-tour-anchors';
import { ExplorerFilterComponent } from '../../../../components/labels/explorer-filter.component';
import { EXPLORER_SECTIONS, ExplorerSectionId } from '../../../../models/explorer.model';
import { BranchTreeNode } from '../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../services/agents-page-store.service';
import { ExplorerToolsStore } from '../../../../services/explorer-tools-store.service';
import { SurfaceDragService } from '../../../../services/surface-drag.service';
import { AgentsSectionComponent } from './agents-section/agents-section.component';
import { BranchesFilterComponent } from './branches-filter/branches-filter.component';
import { ExplorerContextMenuComponent } from './explorer-context-menu/explorer-context-menu.component';
import { ExplorerMenuItem, ExplorerMenuPosition } from './explorer-context-menu/explorer-menu.model';
import {
    agentsSectionMenuItems,
    deleteSelectedMenuItem,
    gateSelectionMenuItems,
    menuPositionFromClick,
    sectionLabelsMenuItem,
    toolsSectionAddMenuItems,
    toolsSectionMenuItems,
} from './explorer-menu.util';
import { SurfacesSectionComponent } from './surfaces-section/surfaces-section.component';
import { ToolsFilterComponent } from './tools-section/tools-filter/tools-filter.component';
import { ToolsSectionComponent } from './tools-section/tools-section.component';
import { ToolsSortComponent } from './tools-section/tools-sort/tools-sort.component';

const SIDEBAR_STORAGE_KEY = 'agents';
/**
 * Matches .explorer__section-body--fill's CSS min-height — the floor a resize drag must never push
 * the filling section below. 84 = 3 full tree rows (tree-node.component.scss: .row min-height 28px),
 * so the filling section never bottoms out mid-row.
 */
const FILL_BODY_MIN_HEIGHT = 84;
import {
    ExplorerTreeAttachSurfaceEvent,
    ExplorerTreeMenuEvent,
    ExplorerTreeMenuOpenEvent,
} from './tree-node/tree-node.component';
import { TreeSearchComponent } from './tree-search/tree-search.component';

@Component({
    selector: 'app-explorer',
    imports: [
        CdkTrapFocus,
        MatTooltip,
        AppSvgIconComponent,
        SidebarToggleButtonComponent,
        TreeSearchComponent,
        SectionHeaderComponent,
        BranchesFilterComponent,
        AgentsSectionComponent,
        SurfacesSectionComponent,
        ToolsSectionComponent,
        ToolsFilterComponent,
        ToolsSortComponent,
        ExplorerFilterComponent,
        ExplorerContextMenuComponent,
        DragHoverDirective,
        ResizableSectionDirective,
        ResizableSidebarDirective,
    ],
    templateUrl: './explorer.component.html',
    styleUrls: ['./explorer.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ExplorerComponent {
    protected readonly store: AgentsPageStore = inject(AgentsPageStore);
    protected readonly tourAnchors = CREATE_AGENT_TOUR_ANCHORS;
    protected readonly toolTourAnchors = CREATE_TOOL_TOUR_ANCHORS;
    private readonly tools = inject(ExplorerToolsStore);
    private readonly surfaceDrag = inject(SurfaceDragService);
    private readonly permissions = inject(PermissionsService);
    private readonly el = inject(ElementRef<HTMLElement>);
    private readonly sidebarWidthService = inject(SidebarWidthService);
    private readonly sectionHeightService = inject(SectionHeightService);
    private readonly toolTourActions = inject(CreateCustomToolTourActions);
    private readonly destroyRef = inject(DestroyRef);
    private readonly sectionHeightSignals = new Map<ExplorerSectionId, Signal<number | null>>();

    protected readonly sidebarStorageKey = SIDEBAR_STORAGE_KEY;
    /** Same floor as the fill body's CSS min-height, so a manual drag can't cut a tree row off either. */
    protected readonly sectionMinHeight = FILL_BODY_MIN_HEIGHT;
    /** No fixed cap: `sectionMaxHeightFn` bounds a drag by the space the other sections leave. */
    protected readonly sectionMaxHeightCap = Number.MAX_SAFE_INTEGER;
    protected readonly sidebarWidth = this.sidebarWidthService.getWidth(SIDEBAR_STORAGE_KEY);

    @HostBinding('style.width.px')
    get hostWidth(): number {
        return this.sidebarWidth();
    }

    /** Feeds FILL_BODY_MIN_HEIGHT to .explorer__section-body--fill's min-height, so the two can't drift apart. */
    @HostBinding('style.--fill-body-min-height')
    protected get fillBodyMinHeightCss(): string {
        return `${FILL_BODY_MIN_HEIGHT}px`;
    }

    protected get hostElement(): HTMLElement {
        return this.el.nativeElement;
    }

    /**
     * Re-clamps the sections' stored heights once more per render, after the DOM has fully
     * settled from whatever just changed (e.g. Tools' fill role flipping on expand/collapse).
     * `sectionHeight()` below also clamps live during the same change-detection pass that flips
     * a fill role, but at that point an earlier-evaluated sibling in the template can still read
     * a later one's pre-update DOM state — producing a wrong value for one frame that visibly
     * jumps before settling. Read here runs only once the whole tick's DOM writes are committed
     * (accurate measurements), and write reapplies the corrected value before the browser paints,
     * so that wrong frame is never actually shown.
     */
    constructor() {
        afterRenderEffect({
            earlyRead: () => this.store.sectionOrder().map((id) => [id, this.sectionHeight(id)] as const),
            write: (heights) => {
                for (const [id, height] of heights()) this.applyCorrectedHeight(id, height);
            },
        });
        this.destroyRef.onDestroy(
            this.toolTourActions.register({
                revealToolsSection: () => this.store.revealSection('tools'),
                closeExplorerMenu: () => this.closeMenu(),
            })
        );
    }

    private applyCorrectedHeight(sectionId: ExplorerSectionId, corrected: number | null): void {
        if (corrected == null) return;
        this.sectionHeightService.setHeight(
            this.sectionHeightKey(sectionId),
            corrected,
            this.sectionMinHeight,
            Number.POSITIVE_INFINITY
        );
    }

    readonly selectNode = output<BranchTreeNode>();
    readonly addInSection = output<ExplorerSectionId>();
    readonly close = output<void>();
    readonly treeMenuAction = output<ExplorerTreeMenuEvent>();
    readonly attachSharedSurface = output<ExplorerTreeAttachSurfaceEvent>();

    readonly filterOpen = signal<boolean>(false);

    /** Who may edit agents may create, edit and delete agent labels from the filter; the same for shared surfaces. */
    protected readonly canEditAgentLabels = computed<boolean>(() => {
        this.permissions.active();
        return this.permissions.can(ResourceCode.Agents, ActionCode.Update);
    });
    protected readonly canEditSurfaceLabels = computed<boolean>(() => {
        this.permissions.active();
        return this.permissions.can(ResourceCode.Surfaces, ActionCode.Update);
    });

    readonly menuOpen = signal<boolean>(false);
    readonly menuPosition = signal<ExplorerMenuPosition>({ x: 0, y: 0 });
    readonly menuItems = signal<ExplorerMenuItem[]>([]);
    /** The row whose ⋮ opened the menu, and that ⋮ itself. */
    private menuTarget: Pick<ExplorerTreeMenuOpenEvent, 'node' | 'trigger'> | null = null;

    toggleFilter(): void {
        this.filterOpen.update((v) => !v);
    }

    closeFilter(): void {
        this.filterOpen.set(false);
    }

    /** Escape closes the filter; its focus trap returns the focus to the Sections button. */
    onFilterEscape(event: Event): void {
        event.stopPropagation();
        this.closeFilter();
    }

    onSearchChange(q: string): void {
        this.store.setSearch(q);
    }

    onSelect(node: BranchTreeNode): void {
        this.selectNode.emit(node);
    }

    /** Spring-load a collapsed section while a shared surface is dragged over its header. */
    onSectionDragHover(id: ExplorerSectionId): void {
        if (!this.surfaceDrag.isDragging()) return;
        if (!this.store.isSectionExpanded(id)) this.store.toggleSection(id);
    }

    onTreeMenuAction(event: ExplorerTreeMenuEvent): void {
        this.treeMenuAction.emit(event);
    }

    onAttachSharedSurface(event: ExplorerTreeAttachSurfaceEvent): void {
        this.attachSharedSurface.emit(event);
    }

    /** Opens the menu with the items the user may pick. */
    onTreeMenuOpen(event: ExplorerTreeMenuOpenEvent): void {
        // A row's items come judged on its own item (`isTreeNodeMenuItemAllowed`, the tool actions): only a section
        // header's items are judged on the role here.
        const items =
            event.node.kind === 'section-header'
                ? event.items.filter((item) => this.permissions.can(item.resource, item.action))
                : event.items;
        if (items.length === 0) return;
        this.menuTarget = { node: event.node, trigger: event.trigger };
        this.menuItems.set(items);
        this.menuPosition.set(event.position);
        this.menuOpen.set(true);
    }

    onAgentsSectionMenu(event: MouseEvent): void {
        this.onTreeMenuOpen({
            node: { kind: 'section-header', section: 'agents' },
            items: gateSelectionMenuItems(
                agentsSectionMenuItems(this.store.actionAgentIds().length),
                this.store.agents().filter((agent) => this.store.actionAgentIds().includes(agent.id)),
                this.permissions
            ),
            position: menuPositionFromClick(event),
            trigger: event.currentTarget as HTMLElement,
        });
    }

    /** The Shared Surfaces or Tools header's ⋮: "Labels…", "Delete selected" and, for tools, the list actions. */
    onSectionMenu(section: 'surfaces' | 'tools', event: MouseEvent): void {
        const count = section === 'tools' ? this.tools.actionTools().length : this.store.actionSurfaceIds().length;
        this.onTreeMenuOpen({
            node: { kind: 'section-header', section },
            items:
                section === 'tools'
                    ? gateSelectionMenuItems(
                          toolsSectionMenuItems(count, this.tools.hasExportableTools()),
                          this.tools.actionTools(),
                          this.permissions
                      )
                    : [
                          sectionLabelsMenuItem(ResourceCode.Surfaces, count),
                          deleteSelectedMenuItem(ResourceCode.Surfaces, count),
                      ],
            position: menuPositionFromClick(event),
            trigger: event.currentTarget as HTMLElement,
        });
    }

    /** The Tools header's "+": which kind of tool to create. */
    onToolsAdd(event: MouseEvent): void {
        this.onTreeMenuOpen({
            node: { kind: 'section-header', section: 'tools' },
            items: toolsSectionAddMenuItems(),
            position: menuPositionFromClick(event),
            trigger: event.currentTarget as HTMLElement,
        });
    }

    onMenuItemAction(action: string): void {
        const target = this.menuTarget;
        // Off the item first: a dialog the action opens returns the focus to what had it, and the item goes away.
        target?.trigger.focus();
        this.closeMenu();
        if (!target) return;
        this.treeMenuAction.emit({ ...target, action });
    }

    /** Focus goes back to the ⋮ first, so an action that moves focus elsewhere (rename, a dialog) still wins. */
    closeMenu(): void {
        this.menuTarget?.trigger.focus();
        this.menuOpen.set(false);
        this.menuTarget = null;
    }

    onAdd(section: ExplorerSectionId): void {
        this.addInSection.emit(section);
    }

    onClose(): void {
        this.close.emit();
    }

    /**
     * Manually-resized height for a non-filling section body, or null if the user never dragged
     * its handle. Re-clamped against the current layout on every read (not just live drags) —
     * a section can flip from filling to fixed-height when a later section expands and claims
     * the fill role, and a height stored under a roomier layout would otherwise push whatever
     * now needs its own floor (e.g. a freshly-opened Tools section) off the bottom of the container.
     */
    sectionHeight(sectionId: ExplorerSectionId): number | null {
        if (this.shouldFillBody(sectionId)) return null;
        const stored = this.sectionHeightSignal(sectionId)();
        if (stored == null) return null;
        return Math.min(stored, this.computeMaxHeight(sectionId, this.sectionMinHeight));
    }

    sectionLabel(sectionId: ExplorerSectionId): string {
        return EXPLORER_SECTIONS.find((section) => section.id === sectionId)?.headerLabel ?? '';
    }

    sectionHeightKey(sectionId: ExplorerSectionId): string {
        return `${SIDEBAR_STORAGE_KEY}:${sectionId}`;
    }

    /** Expands a collapsed section as soon as the user starts dragging its resize handle. */
    ensureExpanded(sectionId: ExplorerSectionId): void {
        if (!this.store.isSectionExpanded(sectionId)) {
            this.store.toggleSection(sectionId);
        }
    }

    /**
     * Caps how far a section can grow when dragged: the space left once the sections above keep their height, the
     * collapsed ones their header, and the expanded ones below their header plus a floor of three rows (or their
     * content, if shorter). Those below give up their height to the dragged one, down to that floor.
     */
    sectionMaxHeightFn(sectionId: ExplorerSectionId, target: HTMLElement): () => number {
        return () => this.computeMaxHeight(sectionId, target.getBoundingClientRect().height);
    }

    /**
     * How tall `sectionId` can be without pushing a header off the explorer or squeezing an expanded section below
     * it under its floor — the budget `sectionMaxHeightFn` enforces live during a drag, also used to re-clamp a
     * stored height outside of a drag (see `sectionHeight`). `floor` is the smallest result allowed: a live drag
     * passes the section's current height (never shrink below where the pointer already dragged it to); a static
     * re-clamp passes `sectionMinHeight` instead, so a stale stored value can shrink all the way down to fit.
     */
    private computeMaxHeight(sectionId: ExplorerSectionId, floor: number): number {
        // Closed, the explorer is slid shut (SidebarSlideComponent): no cap, so nothing measured while it is shut can
        // clamp the stored heights. Read first, so opening it again re-runs every clamp against the real layout.
        if (!this.store.showSidebar()) return Number.POSITIVE_INFINITY;
        const container = this.el.nativeElement.querySelector('.explorer__sections') as HTMLElement | null;
        if (!container) return Number.POSITIVE_INFINITY;

        const order = this.store.sectionOrder();
        const index = order.indexOf(sectionId);
        let reserved = 0;
        for (const id of order) {
            if (id === sectionId || !this.store.isSectionVisible(id)) continue;
            const sectionEl = this.el.nativeElement.querySelector(`[data-section-id="${id}"]`) as HTMLElement | null;
            if (!sectionEl) continue;
            // Measured from the header, not the whole section: when toggling this id is what triggered the
            // recompute, its body can still render its old height for one frame (Angular's [hidden] update races).
            const headerHeight =
                (sectionEl.firstElementChild as HTMLElement | null)?.getBoundingClientRect().height ?? 0;

            if (!this.store.isSectionExpanded(id)) {
                reserved += headerHeight;
            } else if (order.indexOf(id) < index) {
                // Above: keeps its height.
                reserved += sectionEl.getBoundingClientRect().height;
            } else {
                // Below: gives way down to three rows, or its whole content if that is shorter.
                const body = sectionEl.querySelector('.explorer__section-body') as HTMLElement | null;
                const contentHeight = body?.scrollHeight ?? FILL_BODY_MIN_HEIGHT;
                reserved += headerHeight + Math.min(FILL_BODY_MIN_HEIGHT, contentHeight);
            }
        }

        const containerHeight = container.getBoundingClientRect().height;
        return Math.round(Math.max(floor, containerHeight - reserved));
    }

    private sectionHeightSignal(sectionId: ExplorerSectionId): Signal<number | null> {
        let sig = this.sectionHeightSignals.get(sectionId);
        if (!sig) {
            sig = this.sectionHeightService.getHeight(this.sectionHeightKey(sectionId), this.sectionMinHeight);
            this.sectionHeightSignals.set(sectionId, sig);
        }
        return sig;
    }

    /**
     * The lowest expanded section absorbs the leftover height and scrolls, but only when no visible section sits
     * below it: otherwise it would push those headers to the bottom. Upper ones size to content so rows are never
     * painted under the next header.
     */
    shouldFillBody(sectionId: ExplorerSectionId): boolean {
        return this.isLowestExpanded(sectionId) && !this.hasVisibleSectionBelow(sectionId);
    }

    /**
     * The lowest expanded section with collapsed sections below it sizes to its content, capped by the space left
     * (its body scrolls), so the headers below follow right under it and the empty space stays at the bottom.
     */
    shouldShrinkBody(sectionId: ExplorerSectionId): boolean {
        return this.isLowestExpanded(sectionId) && this.hasVisibleSectionBelow(sectionId);
    }

    private isLowestExpanded(sectionId: ExplorerSectionId): boolean {
        return this.store.isSectionExpanded(sectionId) && this.lastExpandedVisibleSection() === sectionId;
    }

    private hasVisibleSectionBelow(sectionId: ExplorerSectionId): boolean {
        const order = this.store.sectionOrder();
        return order.slice(order.indexOf(sectionId) + 1).some((id) => this.store.isSectionVisible(id));
    }

    private lastExpandedVisibleSection(): ExplorerSectionId | null {
        let last: ExplorerSectionId | null = null;
        for (const id of this.store.sectionOrder()) {
            if (this.store.isSectionVisible(id) && this.store.isSectionExpanded(id)) {
                last = id;
            }
        }
        return last;
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
