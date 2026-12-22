import { Component, computed, effect, ElementRef, inject, input, output, viewChild } from '@angular/core';
import { FetchErrorStateComponent, SpinnerComponent } from '@shared/components';
import { ActionCode, ResourceCode } from '@shared/models';
import { canOnEntity, selectionDenialReason } from '@shared/utils';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { LabelPickerComponent } from '../../../../../components/labels/label-picker.component';
import { BranchTreeNode, nodeKey } from '../../../../../models/tree-node.model';
import { AgentsPageStore } from '../../../../../services/agents-page-store.service';
import { ExplorerToolActionsService } from '../../../../../services/explorer-tool-actions.service';
import { ExplorerToolsStore } from '../../../../../services/explorer-tools-store.service';
import { ExportBarComponent } from '../export-bar/export-bar.component';
import { ExplorerTreeMenuEvent, ExplorerTreeMenuOpenEvent, TreeNodeComponent } from '../tree-node/tree-node.component';

// The next page starts loading a little before the list's end scrolls into view.
const SENTINEL_MARGIN = '0px 0px 200px 0px';

/**
 * The explorer's Tools section: one row per tool (custom, built-in, MCP), narrowed by the Filter tools popover. Pages
 * of the list load as its end scrolls into view.
 */
@Component({
    selector: 'app-tools-section',
    imports: [TreeNodeComponent, FetchErrorStateComponent, ExportBarComponent, LabelPickerComponent, SpinnerComponent],
    templateUrl: './tools-section.component.html',
    styleUrls: ['./tools-section.component.scss'],
})
export class ToolsSectionComponent {
    /** The element the section scrolls in; the next page loads as the list's end nears its bottom edge. */
    readonly scrollRoot = input<HTMLElement | null>(null);
    readonly selectNode = output<BranchTreeNode>();
    readonly menuAction = output<ExplorerTreeMenuEvent>();
    readonly menuOpen = output<ExplorerTreeMenuOpenEvent>();

    private readonly sentinel = viewChild<ElementRef<HTMLElement>>('sentinel');

    /**
     * The sentinel is drawn only while another page exists and no page (first or next) is loading, so each landed
     * page brings a new one; observing it reports at once whether it is already in view, which keeps loading until
     * the view is full.
     */
    private readonly loadNextPageOnSentinel = effect((onCleanup) => {
        const sentinel = this.sentinel()?.nativeElement;
        if (!sentinel || typeof IntersectionObserver === 'undefined') return;
        const observer = new IntersectionObserver(
            (entries) => {
                if (entries.some((entry) => entry.isIntersecting)) this.tools.loadMore();
            },
            { root: this.scrollRoot(), rootMargin: SENTINEL_MARGIN }
        );
        observer.observe(sentinel);
        onCleanup(() => observer.disconnect());
    });

    protected readonly store = inject(AgentsPageStore);
    protected readonly tools = inject(ExplorerToolsStore);
    protected readonly toolActions = inject(ExplorerToolActionsService);
    protected readonly trackByKey = (_: number, node: BranchTreeNode) => nodeKey(node);
    private readonly permissions = inject(PermissionsService);
    /** Why "Export" is off: the ticked tools the user may not export; null when none. */
    protected readonly exportDenialReason = computed(() =>
        selectionDenialReason(
            this.tools.toolsToExport(),
            (tool) => canOnEntity(tool, ActionCode.Export, this.permissions, ResourceCode.Tools),
            'export'
        )
    );

    constructor() {
        this.tools.load();
    }
}
