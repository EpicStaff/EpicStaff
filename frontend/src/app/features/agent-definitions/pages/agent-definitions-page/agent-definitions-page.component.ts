import { CdkTrapFocus } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    HostListener,
    inject,
    Injector,
    OnInit,
    ResourceRef,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ActivatedRoute, Router } from '@angular/router';
import {
    AppSvgIconComponent,
    AuthorshipDetailsDialogService,
    ConfirmationDialogService,
    SidebarSlideComponent,
    UNSAVED_CHANGES_RESULT,
    UnsavedChangesDialogService,
} from '@shared/components';
import { HideInlineSubtitleOnOverflowDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { escapeHtml, recycleBinNotice, takeQueryParams } from '@shared/utils';
import { defer, Observable, of, Subject } from 'rxjs';
import { defaultIfEmpty, finalize, map, switchMap, take, takeUntil, tap } from 'rxjs/operators';

import { CanComponentDeactivate } from '../../../../core/guards/unsaved-changes.guard';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { CreateAgentTourActions } from '../../../create-agent-tour/create-agent-tour-actions.service';
import { CREATE_AGENT_TOUR_ANCHORS } from '../../../create-agent-tour/create-agent-tour-anchors';
import { CustomToolsPort } from '../../../tools/pages/tools-list-page/components/tools-list/custom-tools.port';
import { McpToolsPort } from '../../../tools/pages/tools-list-page/components/tools-list/mcp-tools.port';
import { LabelsFieldComponent } from '../../components/labels/labels-field.component';
import { AgentDefinition, AgentInstruction, AgentSurfacePlace } from '../../models/agent-definition.model';
import { AgentFocus, ExplorerSectionId } from '../../models/explorer.model';
import { CreateSurfaceRequest } from '../../models/surface.model';
import { SURFACE_CATEGORIES, SurfaceCategoryConfig, SurfaceCategoryId } from '../../models/surface-category.model';
import {
    SurfaceUsage,
    surfaceUsageAgentCount,
    surfaceUsageFlowCount,
    surfaceUsageTotal,
} from '../../models/surface-usage.model';
import { BranchTreeNode } from '../../models/tree-node.model';
import { AgentSaveResult, AgentsPageStore } from '../../services/agents-page-store.service';
import { ExplorerToolActionsService } from '../../services/explorer-tool-actions.service';
import { ExplorerToolsStore, toolKey } from '../../services/explorer-tools-store.service';
import { SurfaceCatalogsStore } from '../../services/surface-catalogs-store.service';
import {
    buildDeleteAgentDialog,
    buildDeleteSurfaceDialog,
    DELETE_CONFIRM_DIALOG_WIDTH,
} from '../../utils/delete-confirmation.util';
import { AgentDetailComponent, AgentSavePayload } from './components/agent-detail/agent-detail.component';
import { AgentDocPreviewComponent } from './components/agent-doc-preview/agent-doc-preview.component';
import { DetailCrumb, DetailHeaderComponent } from './components/detail-header/detail-header.component';
import { EmptyDetailComponent } from './components/empty-detail/empty-detail.component';
import { ExplorerComponent } from './components/explorer/explorer.component';
import { ExplorerMenuSubject } from './components/explorer/explorer-context-menu/explorer-menu.model';
import {
    AGENTS_SECTION_MENU_ACTION,
    canDuplicateAgent,
    DELETE_SELECTED_ACTION,
    LABELS_MENU_ACTION,
    TOOL_MENU_ACTION,
    TOOLS_SECTION_MENU_ACTION,
} from './components/explorer/explorer-menu.util';
import { ExplorerSelectionClearingDirective } from './components/explorer/explorer-selection-clearing.directive';
import {
    ExplorerTreeAttachSurfaceEvent,
    ExplorerTreeMenuEvent,
} from './components/explorer/tree-node/tree-node.component';
import { SurfaceDetailComponent } from './components/surface-detail/surface-detail.component';
import {
    SurfaceSummaryDialogComponent,
    SurfaceSummaryDialogData,
} from './components/surface-summary-dialog/surface-summary-dialog.component';
import {
    SurfaceUsageDialogComponent,
    SurfaceUsageDialogData,
} from './components/surface-usage-dialog/surface-usage-dialog.component';
import { CustomToolPaneComponent } from './components/tool-detail/custom-tool-pane.component';
import { McpToolPaneComponent } from './components/tool-detail/mcp-tool-pane.component';

@Component({
    selector: 'app-agent-definitions-page',
    imports: [
        ExplorerSelectionClearingDirective,
        HideInlineSubtitleOnOverflowDirective,
        ExplorerComponent,
        SidebarSlideComponent,
        AgentDetailComponent,
        SurfaceDetailComponent,
        EmptyDetailComponent,
        AgentDocPreviewComponent,
        DetailHeaderComponent,
        CustomToolPaneComponent,
        McpToolPaneComponent,
        LabelsFieldComponent,
        AppSvgIconComponent,
        OverlayModule,
        CdkTrapFocus,
        MatTooltip,
    ],
    templateUrl: './agent-definitions-page.component.html',
    styleUrls: ['./agent-definitions-page.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [
        AgentsPageStore,
        SurfaceCatalogsStore,
        ExplorerToolsStore,
        // The Tools page's ports, for the tool actions the explorer and the tool pane share.
        CustomToolsPort,
        McpToolsPort,
        ExplorerToolActionsService,
    ],
})
export class AgentDefinitionsPageComponent implements OnInit, CanComponentDeactivate {
    protected readonly store: AgentsPageStore = inject(AgentsPageStore);
    protected readonly tools = inject(ExplorerToolsStore);
    private readonly toolActions = inject(ExplorerToolActionsService);
    private readonly unsavedChangesDialog: UnsavedChangesDialogService = inject(UnsavedChangesDialogService);
    private readonly confirmationDialog: ConfirmationDialogService = inject(ConfirmationDialogService);
    private readonly recycleBinSettings: RecycleBinSettingsService = inject(RecycleBinSettingsService);
    private readonly dialog: Dialog = inject(Dialog);
    private readonly injector: Injector = inject(Injector);
    private readonly route: ActivatedRoute = inject(ActivatedRoute);
    private readonly router: Router = inject(Router);
    private readonly permissions: PermissionsService = inject(PermissionsService);
    private readonly authorshipDetailsDialog = inject(AuthorshipDetailsDialogService);
    private readonly toast: ToastService = inject(ToastService);
    private readonly createAgentTourActions = inject(CreateAgentTourActions);
    private readonly destroyRef = inject(DestroyRef);

    protected readonly tourAnchors = CREATE_AGENT_TOUR_ANCHORS;

    /** Read-only mode when the active org can't mutate agents/surfaces. */
    protected readonly agentsReadOnly = computed<boolean>(() => {
        this.permissions.active();
        return !this.permissions.canAny(ResourceCode.Agents, [ActionCode.Create, ActionCode.Update, ActionCode.Delete]);
    });

    /** Can the selected item (agent or surface) be duplicated in the active org? */
    protected readonly canDuplicateSelected = computed<boolean>(() => {
        this.permissions.active();
        const agent = this.store.selectedAgent();
        if (agent) return canDuplicateAgent(agent.id, this.store.surfaces(), this.permissions);
        if (this.store.selectedSurface()) return this.permissions.can(ResourceCode.Surfaces, ActionCode.Create);
        return false;
    });

    /** Can the selected item (agent or surface) be deleted in the active org? */
    protected readonly canDeleteSelected = computed<boolean>(() => {
        this.permissions.active();
        if (this.store.selectedAgent()) return this.permissions.can(ResourceCode.Agents, ActionCode.Delete);
        if (this.store.selectedSurface()) return this.permissions.can(ResourceCode.Surfaces, ActionCode.Delete);
        return false;
    });

    /**
     * Authorship is read-only, so anyone who can see the agent may view it — no permission gate.
     * Only agents: a selected surface renders the surface view, whose card menu has its own entry.
     */
    protected readonly canViewSelectedDetails = computed<boolean>(() => this.store.selectedAgent() !== null);

    /** Kebab is worth showing only if at least one action is permitted. */
    protected readonly canOpenHeaderMenu = computed<boolean>(
        () => this.canDuplicateSelected() || this.canViewSelectedDetails() || this.canDeleteSelected()
    );

    private readonly agentDetail = viewChild(AgentDetailComponent);
    private readonly headerMenuTrigger = viewChild<string, ElementRef<HTMLButtonElement>>('headerMenuTrigger', {
        read: ElementRef,
    });

    // Surfaces whose delete confirmation is being prepared or shown: a repeat click must not stack a second one.
    private readonly surfaceDeletesInFlight = new Set<number>();
    // `?agentId=` and `?surfaceId=`, taken from the URL at init and applied once the agent list has loaded
    private queryPreselect: Partial<Record<'agentId' | 'surfaceId', string>> = {};
    private sawLoading = false;

    /** Edits the agent editor holds that no save has been sent for. */
    private readonly editorDirty = signal<boolean>(false);
    /** The result of the agent save under way; null once it has landed. */
    private readonly agentSave = signal<Observable<AgentSaveResult> | null>(null);
    /** The agent save a leave waits on: the leave's dialog gives the reason it failed, so no toast does. */
    private saveAwaitedByLeave: Observable<AgentSaveResult> | null = null;
    /** Fires as a leave starts, so that one still waiting gives way to it. */
    private readonly leaveStarted = new Subject<void>();

    protected readonly hasUnsavedChanges = computed<boolean>(() => this.editorDirty() || this.agentSave() !== null);

    protected readonly selectedSurfaceUsageFailed = computed<boolean>(
        () => this.store.selectedSurfaceUsage.error() !== undefined
    );

    /** Null until the server has answered; the "Used by" button shows an ellipsis meanwhile. */
    protected readonly selectedSurfaceUsageCount = computed<number | null>(() => {
        const usage = this.store.selectedSurfaceUsage;
        return usage.hasValue() ? surfaceUsageTotal(usage.value()) : null;
    });

    protected readonly selectedSurfacePlace = computed<SurfaceCategoryConfig | null>(() => {
        const place = this.store.selectedSurfaceView()?.place;
        if (!place) return null;
        return SURFACE_CATEGORIES.find((c) => c.id === place) ?? null;
    });

    protected readonly canUpdateAgents = computed<boolean>(() => {
        this.permissions.active();
        return this.permissions.can(ResourceCode.Agents, ActionCode.Update);
    });

    /** The agent shown, as a key of the agent labels (`LabelScope`); null while drafting. */
    protected readonly selectedAgentLabelKey = computed<string | null>(() => {
        const agent = this.store.selectedAgent();
        return agent ? String(agent.id) : null;
    });

    /** The shared surface shown, as a key of the surface labels; null for an owned surface, which has none. */
    protected readonly selectedSurfaceLabelKey = computed<string | null>(() => {
        const surface = this.store.selectedSurfaceView()?.surface;
        return surface && surface.owner_agent == null ? String(surface.id) : null;
    });

    protected readonly canUpdateSurfaces = computed<boolean>(() => {
        this.permissions.active();
        return this.permissions.can(ResourceCode.Surfaces, ActionCode.Update);
    });

    protected readonly surfaceCrumbs = computed<DetailCrumb[]>(() => {
        const sv = this.store.selectedSurfaceView();
        if (!sv) return [];
        if (sv.ownerAgent) {
            return [
                { label: 'AGENTS' },
                { label: sv.ownerAgent.name, navAgentId: sv.ownerAgent.id },
                { label: 'Surfaces', navAgentSurfacesId: sv.ownerAgent.id },
                { label: sv.surface.name },
            ];
        }
        return [{ label: 'SHARED SURFACES' }, { label: sv.surface.name }];
    });

    protected readonly docCrumbs = computed<DetailCrumb[]>(() => {
        const doc = this.store.selectedAgentDoc();
        if (!doc) return [];
        return [
            { label: 'AGENTS' },
            { label: doc.agent.name, navAgentId: doc.agent.id },
            { label: 'Instructions', navAgentInstructionsId: doc.agent.id },
            { label: doc.instruction.name },
        ];
    });

    protected readonly toolCrumbs = computed<DetailCrumb[]>(() => {
        const selected = this.tools.selectedTool();
        if (selected) {
            return [{ label: 'TOOLS' }, { label: selected.tool.name }];
        }
        const draft = this.tools.draftTool();
        if (draft) return [{ label: 'TOOLS' }, { label: draft.kind === 'mcp' ? 'New MCP tool' : 'New Python tool' }];
        // A tool just created from a draft, until the tree has reloaded it.
        return [{ label: 'TOOLS' }];
    });

    /** One key per editor instance: another tool or a new draft rebuilds the pane; its own saves never do. */
    protected readonly toolEditorKeys = computed<string[]>(() => {
        const editor = this.tools.toolEditor();
        return editor ? [editor.key] : [];
    });

    protected readonly agentCrumbs = computed<DetailCrumb[]>(() => {
        const agent = this.store.selectedAgent();
        if (agent) {
            return [{ label: 'AGENTS' }, { label: agent.name }];
        }
        const s = this.store.selectedSurface();
        if (s) return [{ label: 'SHARED SURFACES' }, { label: s.name }];
        return [];
    });

    constructor() {
        // Register with the Create Agent tour so starting it abandons any draft the user had opened before — the tour's
        // `add-agent` step opens a fresh one, and operating on an existing draft would corrupt state (two Name fields,
        // second Create agent click rejected). A no-op when no draft is open, which is the normal case.
        const unregisterDraftDiscarder = this.createAgentTourActions.registerDraftDiscarder(() => {
            if (this.store.isDraftingAgent()) this.store.cancelDraft();
        });
        this.destroyRef.onDestroy(unregisterDraftDiscarder);

        // An opened instruction can disappear (deleted, list shortened, agent gone): fall back to its agent.
        effect(() => {
            const selection = this.store.selectedNode();
            if (selection.kind !== 'agent-doc' || this.store.selectedAgentDoc()) return;
            if (this.store.agents().some((agent) => agent.id === selection.id)) this.store.selectAgent(selection.id);
            else this.store.clearSelection();
        });

        effect(() => {
            const loading = this.store.loading();
            if (loading) {
                this.sawLoading = true;
                return;
            }
            // Only the end of a load reruns this: not the lists and selection the preselect reads and sets.
            if (this.sawLoading) untracked(() => this.applyQueryPreselect());
        });
    }

    /** `?agentId=` selects that agent; `?surfaceId=` opens that surface where it lives. An unknown id is ignored. */
    private applyQueryPreselect(): void {
        const { agentId, surfaceId } = this.queryPreselect;
        this.queryPreselect = {};
        if (agentId != null) {
            const id = Number(agentId);
            if (this.store.agents().some((agent) => agent.id === id)) this.store.selectAgent(id);
        }
        if (surfaceId == null) return;
        const surface = this.store.surfaces().find((s) => s.id === Number(surfaceId));
        if (!surface) return;
        if (surface.owner_agent != null) {
            this.store.selectAgent(surface.owner_agent);
        } else {
            this.store.openSharedSurfaceSource(surface.id);
        }
    }

    ngOnInit(): void {
        this.queryPreselect = takeQueryParams(this.route, this.router, ['agentId', 'surfaceId']);
        this.store.load();
    }

    onDirtyChange(isDirty: boolean): void {
        this.editorDirty.set(isDirty);
    }

    onSelectNode(node: BranchTreeNode): void {
        this.guardUnsaved(() => {
            if (node.kind === 'surface') {
                this.store.selectSurface(node.surfaceId, node.ownerAgentId);
            } else if (node.kind === 'agent') {
                this.store.selectAgent(node.agentId);
            } else if (node.kind === 'agent-doc') {
                this.openDocInEdit = false;
                this.store.selectAgentDoc(node.agentId, node.instructionIndex);
            } else if (node.kind === 'tool') {
                this.store.selectTool(node.toolKind, node.toolId);
            } else if (node.kind === 'group') {
                const surfacesMatch = /^agent:(\d+):surfaces$/.exec(node.id);
                const instructionsMatch = /^agent:(\d+):instructions$/.exec(node.id);
                if (surfacesMatch) {
                    this.store.selectAgentSurfaces(Number(surfacesMatch[1]));
                } else if (instructionsMatch) {
                    this.store.selectAgentInstructions(Number(instructionsMatch[1]));
                }
            }
        });
    }

    /** From a crumb or the instruction preview: like a click in the explorer, it waits for the agent's edits. */
    onOpenAgent(agentId: number, focus: AgentFocus = 'all'): void {
        this.guardUnsaved(() => this.store.selectAgent(agentId, focus));
    }

    onAddInSection(section: ExplorerSectionId): void {
        this.guardUnsaved(() => {
            if (section === 'surfaces') this.store.beginCreateSurface();
            else if (section === 'agents') this.store.beginCreateAgent();
        });
    }

    onExplorerAttachSharedSurface(event: ExplorerTreeAttachSurfaceEvent): void {
        this.store.dropSharedSurfaceOnAgent(event.surfaceId, event.agentId);
    }

    onAddAgent(): void {
        this.guardUnsaved(() => this.store.beginCreateAgent());
    }

    onSaveAgent(payload: AgentSavePayload): void {
        let saved: Observable<AgentSaveResult>;
        if (payload.id == null) {
            this.openDocInEdit = !!payload.openFirstInstructionInEdit;
            saved = this.store.saveNewAgent(
                {
                    name: payload.name,
                    description: payload.description,
                    instruction_list: payload.instruction_list,
                    llm_config: payload.llm_config,
                    use_default_llm_config: payload.use_default_llm_config,
                    fallback_llm_config: payload.fallback_llm_config,
                },
                !!payload.openFirstInstructionInEdit
            );
        } else {
            saved = this.store.updateAgent(payload.id, {
                name: payload.name,
                description: payload.description,
                llm_config: payload.llm_config,
                use_default_llm_config: payload.use_default_llm_config,
                fallback_llm_config: payload.fallback_llm_config,
                max_iter: payload.max_iter,
                max_rpm: payload.max_rpm,
                max_execution_time: payload.max_execution_time,
                prompt_caching_enabled: payload.prompt_caching_enabled,
                max_retry_limit: payload.max_retry_limit,
                default_temperature: payload.default_temperature,
                max_tool_calls: payload.max_tool_calls,
                tool_timeout: payload.tool_timeout,
                max_consecutive_failures: payload.max_consecutive_failures,
                schema_max_retries: payload.schema_max_retries,
            });
        }
        this.editorDirty.set(false);
        this.agentSave.set(saved);
        saved.subscribe((result) => {
            if (this.agentSave() === saved) this.agentSave.set(null);
            if (!result.saved && saved !== this.saveAwaitedByLeave) this.toast.error(result.error);
        });
    }

    onSelectedInstructionList(instructionList: AgentInstruction[]): void {
        const agentId = this.store.selectedAgent()?.id;
        if (agentId == null) return;
        this.store.updateInstructionList(agentId, instructionList);
    }

    onCreateSurfaceForSelected(event: { body: CreateSurfaceRequest; place: SurfaceCategoryId }): void {
        const agentId = this.store.selectedAgent()?.id;
        if (agentId == null) return;
        this.store.createSurfaceForAgent(agentId, event.body, event.place);
    }

    onSetSharedForSelected(event: { surfaceIds: number[]; category: SurfaceCategoryId }): void {
        const agentId = this.store.selectedAgent()?.id;
        if (agentId == null) return;
        this.store.setSharedSurfacesInCategory(event.surfaceIds, agentId, event.category);
    }

    onDropSharedForSelected(event: { surfaceId: number; category: SurfaceCategoryId }): void {
        const agentId = this.store.selectedAgent()?.id;
        if (agentId == null) return;
        this.store.dropSharedSurfaceOnAgent(event.surfaceId, agentId, event.category);
    }

    onSetSurfacePlacesForSelected(event: { surfaceId: number; places: AgentSurfacePlace[] }): void {
        const agentId = this.store.selectedAgent()?.id;
        if (agentId == null) return;
        this.store.setSurfacePlaces(event.surfaceId, agentId, event.places);
    }

    onDetachSurfaceForSelected(surfaceId: number): void {
        const agentId = this.store.selectedAgent()?.id;
        if (agentId == null) return;
        this.store.detachSurfaceFromAgent(surfaceId, agentId);
    }

    onMakeAgentSpecificCopyForSelected(surfaceId: number): void {
        const agentId = this.store.selectedAgent()?.id;
        if (agentId == null) return;
        this.store.makeAgentSpecificCopy(surfaceId, agentId);
    }

    onCreateSurface(body: CreateSurfaceRequest): void {
        this.store.saveNewSurface(body);
        this.editorDirty.set(false);
    }

    onOpenUsage(): void {
        // Flow-editor changes made since the last load must show up.
        this.store.selectedSurfaceUsage.reload();
        this.openUsageDialog(this.store.selectedSurfaceUsage);
    }

    onOpenSurfaceUsage(surfaceId: number): void {
        this.openUsageDialog(this.store.openSurfaceUsage(surfaceId), () => this.store.closeSurfaceUsage());
    }

    onViewSummary(event: { place: SurfaceCategoryId; surfaceIds: number[] }): void {
        this.store.combineSurfaces(event.surfaceIds).subscribe((combined) => {
            if (!combined) return;
            const label = SURFACE_CATEGORIES.find((c) => c.id === event.place)?.label ?? event.place;
            this.dialog.open<void, SurfaceSummaryDialogData>(SurfaceSummaryDialogComponent, {
                width: 'calc(100vw - 2rem)',
                height: 'calc(100vh - 2rem)',
                maxWidth: '100vw',
                panelClass: 'surface-summary-dialog-panel',
                injector: this.injector,
                data: { combined, placeLabel: label, hideInstructions: true, hideDescriptions: true },
            });
        });
    }

    openDocInEdit = false;

    onOpenInstruction(request: { index: number; edit: boolean }): void {
        const id = this.store.selectedAgent()?.id;
        if (id == null) return;
        this.guardUnsaved(() => {
            this.openDocInEdit = request.edit;
            this.store.selectAgentDoc(id, request.index);
        });
    }

    onOpenSurfaceSource(surfaceId: number): void {
        this.guardUnsaved(() => this.store.openSharedSurfaceSource(surfaceId));
    }

    onDeleteAgent(agent: AgentDefinition): void {
        this.onDeleteAgentById(agent.id);
    }

    onDeleteAgentById(agentId: number): void {
        this.confirmDeleteAgent(agentId).subscribe((confirmed) => {
            if (!confirmed) return;
            this.store.deleteAgent(agentId);
            this.editorDirty.set(false);
        });
    }

    onDeleteSurface(surfaceId: number): void {
        this.confirmDeleteSurface(surfaceId).subscribe((confirmed) => {
            if (!confirmed) return;
            this.store.deleteSurface(surfaceId);
            this.editorDirty.set(false);
        });
    }

    onDeleteSelected(): void {
        const a = this.store.selectedAgent();
        if (a) {
            this.onDeleteAgent(a);
            return;
        }
        const s = this.store.selectedSurface();
        if (s) this.onDeleteSurface(s.id);
    }

    readonly headerMenuOpen = signal(false);
    readonly headerMenuPositions: ConnectedPosition[] = [
        { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
        { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
    ];

    toggleHeaderMenu(event: MouseEvent): void {
        event.stopPropagation();
        this.headerMenuOpen.update((open) => !open);
    }

    closeHeaderMenu(): void {
        this.headerMenuOpen.set(false);
    }

    onHeaderDuplicate(): void {
        this.closeHeaderMenuToTrigger();
        const a = this.store.selectedAgent();
        if (a) {
            this.store.duplicateAgent(a.id);
            return;
        }
        const s = this.store.selectedSurface();
        if (s) this.store.duplicateSurface(s.id);
    }

    protected onHeaderViewDetails(): void {
        const agent = this.store.selectedAgent();
        this.closeHeaderMenu();
        if (agent) {
            this.authorshipDetailsDialog.open('Agent Details', agent, this.headerMenuTrigger()?.nativeElement);
        }
    }

    onHeaderDelete(): void {
        this.closeHeaderMenuToTrigger();
        this.onDeleteSelected();
    }

    /** Off the menu item first: a dialog the action opens returns the focus to what had it, and the item goes away. */
    private openUsageDialog(usage: ResourceRef<SurfaceUsage | undefined>, onClosed?: () => void): void {
        this.dialog
            .open<number | undefined, SurfaceUsageDialogData>(SurfaceUsageDialogComponent, {
                width: 'calc(100vw - 2rem)',
                height: 'calc(100vh - 2rem)',
                maxWidth: '100vw',
                panelClass: 'surface-usage-dialog-panel',
                injector: this.injector,
                data: { usage },
            })
            .closed.subscribe((agentId) => {
                onClosed?.();
                if (typeof agentId !== 'number') return;
                this.guardUnsaved(() => this.store.selectAgent(agentId));
            });
    }

    private closeHeaderMenuToTrigger(): void {
        this.headerMenuTrigger()?.nativeElement.focus();
        this.closeHeaderMenu();
    }

    onExplorerTreeMenu(event: ExplorerTreeMenuEvent): void {
        // Labels change in place, so no unsaved-changes prompt.
        if (event.action === LABELS_MENU_ACTION) {
            this.openLabelPicker(event.node, event.trigger);
            return;
        }
        if (event.node.kind === 'tool') {
            this.applyToolRowMenuAction(event);
            return;
        }
        // Read-only: it neither changes the selection nor discards edits, so no unsaved-changes prompt.
        if (event.action === 'view-details') {
            this.openExplorerAgentDetails(event);
            return;
        }
        if (event.action === 'export' && event.node.kind === 'agent') {
            this.store.exportAgent(event.node.agentId);
            return;
        }
        this.guardUnsaved(() => this.applyExplorerTreeMenu(event));
    }

    /**
     * The Tools header's "+" (a new, empty tool in the pane; created on its first valid autosave, with the active
     * label filters) and the rest of its ⋮. False for other menus.
     */
    private applyToolsMenuAction(node: ExplorerMenuSubject, action: string): boolean {
        if (node.kind !== 'section-header' || node.section !== 'tools') return false;
        if (action === TOOLS_SECTION_MENU_ACTION.newPythonTool) this.tools.beginCreateTool('custom');
        else if (action === TOOLS_SECTION_MENU_ACTION.newMcpTool) this.tools.beginCreateTool('mcp');
        else if (action === TOOLS_SECTION_MENU_ACTION.selectAll) {
            this.tools.selectAllVisible();
        } else if (action === TOOLS_SECTION_MENU_ACTION.importPython) {
            this.toolActions.importTools('custom');
        } else if (action === TOOLS_SECTION_MENU_ACTION.importMcp) {
            this.toolActions.importTools('mcp');
        } else if (action === TOOLS_SECTION_MENU_ACTION.deleteUnused) {
            this.toolActions.deleteUnused(this.tools.visibleTools());
        }
        return true;
    }

    /**
     * "Labels…": the label popover at the ⋮ it came from. A section's ⋮, or a row in the multi-selection, edits the
     * multi-selection (or else the item open); any other row edits that row alone.
     */
    private openLabelPicker(node: ExplorerMenuSubject, trigger: HTMLElement): void {
        const agentKeys = () => this.store.actionAgentIds().map(String);
        const surfaceKeys = () => this.store.actionSurfaceIds().map(String);
        if (node.kind === 'section-header') {
            if (node.section === 'agents') this.store.agentLabels.openPicker(agentKeys(), trigger);
            else if (node.section === 'surfaces') this.store.surfaceLabels.openPicker(surfaceKeys(), trigger);
            else if (node.section === 'tools') this.tools.labels.openPicker(this.tools.actionToolKeys(), trigger);
        } else if (node.kind === 'agent') {
            const inSelection = this.store.agentMultiSelection.has(`agent:${node.agentId}`);
            this.store.agentLabels.openPicker(inSelection ? agentKeys() : [String(node.agentId)], trigger);
        } else if (node.kind === 'surface' && node.ownerAgentId == null) {
            const inSelection = this.store.surfaceMultiSelection.has(`surface:${node.surfaceId}`);
            this.store.surfaceLabels.openPicker(inSelection ? surfaceKeys() : [String(node.surfaceId)], trigger);
        } else if (node.kind === 'tool') {
            const inSelection = this.tools.isMultiSelected(node.toolKind, node.toolId);
            this.tools.labels.openPicker(
                inSelection ? this.tools.actionToolKeys() : [toolKey(node.toolKind, node.toolId)],
                trigger
            );
        }
    }

    /**
     * A tool row's ⋮: the Tools page's actions through `ExplorerToolActionsService` (shared with the tool pane's ⋮).
     * Only a copy changes the selection.
     */
    private applyToolRowMenuAction({ node, action, trigger }: ExplorerTreeMenuEvent): void {
        if (node.kind !== 'tool') return;
        const tool = this.tools.findTool(node.toolKind, node.toolId);
        const dto = tool?.pythonTool ?? tool?.mcpTool;
        if (!tool || !dto) return;
        if (action === TOOL_MENU_ACTION.duplicate) {
            this.guardUnsaved(() => this.toolActions.run(tool.kind, dto, 'duplicate', trigger));
        } else if (action === TOOL_MENU_ACTION.viewDetails) {
            this.toolActions.run(tool.kind, dto, 'view_details', trigger);
        } else if (action === TOOL_MENU_ACTION.export) {
            this.toolActions.run(tool.kind, dto, 'export', trigger);
        } else if (action === TOOL_MENU_ACTION.delete) {
            this.toolActions.run(tool.kind, dto, 'delete', trigger);
        }
    }

    /**
     * "Delete selected" in a section's ⋮: the rows picked with Ctrl/Cmd + click or Shift + click, or else the item
     * open in the detail pane.
     */
    private deleteSelected(section: 'agents' | 'surfaces' | 'tools'): void {
        if (section === 'tools') {
            this.toolActions.deleteMany(this.tools.actionTools());
            return;
        }
        const selection = section === 'agents' ? this.store.agentMultiSelection : this.store.surfaceMultiSelection;
        const ids = section === 'agents' ? this.store.actionAgentIds() : this.store.actionSurfaceIds();
        if (ids.length === 0) return;
        if (ids.length === 1) {
            // One item: its own usage-aware confirm.
            if (section === 'agents') this.onDeleteAgentById(ids[0]);
            else this.onDeleteSurface(ids[0]);
            selection.clear();
            return;
        }
        const noun = section === 'agents' ? 'agents' : 'shared surfaces';
        const extra =
            section === 'agents'
                ? ' The surfaces they own go with them.'
                : ' They will be removed from every agent and flow that uses them.';
        this.confirmationDialog
            .confirm(
                {
                    title: `Delete ${ids.length} ${noun}?`,
                    message: `You are about to delete <strong>${ids.length} ${noun}</strong>.${extra} ${recycleBinNotice(this.recycleBinSettings.retentionDays(), ids.length)}`,
                    confirmText: 'Delete',
                    cancelText: 'Cancel',
                    type: 'danger',
                },
                { width: DELETE_CONFIRM_DIALOG_WIDTH }
            )
            .subscribe((result) => {
                if (result !== true) return;
                if (section === 'agents') this.store.deleteAgents(ids);
                else this.store.deleteSurfaces(ids);
            });
    }

    private applyExplorerTreeMenu({ node, action }: ExplorerTreeMenuEvent): void {
        if (node.kind === 'section-header' && action === DELETE_SELECTED_ACTION) {
            this.deleteSelected(node.section);
            return;
        }
        if (this.applyToolsMenuAction(node, action)) return;
        if (node.kind === 'section-header') {
            if (action === AGENTS_SECTION_MENU_ACTION.import) this.store.importAgents();
            else if (action === AGENTS_SECTION_MENU_ACTION.export) this.store.startAgentExport();
            return;
        }

        if (node.kind === 'agent') {
            if (action === 'delete') this.onDeleteAgentById(node.agentId);
            else if (action === 'duplicate') this.store.duplicateAgent(node.agentId);
            return;
        }
        if (node.kind !== 'surface') return;

        switch (action) {
            case 'delete':
                this.onDeleteSurface(node.surfaceId);
                break;
            case 'duplicate':
                this.store.duplicateSurface(node.surfaceId);
                break;
            case 'open-source':
                this.store.openSharedSurfaceSource(node.surfaceId);
                break;
            case 'detach':
                if (node.ownerAgentId != null) {
                    this.store.detachSurfaceFromAgent(node.surfaceId, node.ownerAgentId);
                }
                break;
        }
    }

    canDeactivate(): boolean | Observable<boolean> {
        return this.hasUnsavedChanges() ? this.leaveAgent() : true;
    }

    @HostListener('window:beforeunload', ['$event'])
    onBeforeUnload(event: BeforeUnloadEvent): void {
        if (!this.hasUnsavedChanges()) return;
        event.preventDefault();
        event.returnValue = '';
    }

    private confirmDeleteAgent(agentId: number): Observable<boolean> {
        if (!this.store.agents().some((a) => a.id === agentId)) return of(false);

        const ownedSurfaceCount = this.store.surfaces().filter((s) => s.owner_agent === agentId).length;
        const usage = { agents: 0, flows: 0, chats: 0 };
        const dialog = buildDeleteAgentDialog(usage, ownedSurfaceCount, this.recycleBinSettings.retentionDays());

        return this.confirmationDialog
            .confirm(dialog, { width: DELETE_CONFIRM_DIALOG_WIDTH })
            .pipe(map((result) => result === true));
    }

    private confirmDeleteSurface(surfaceId: number): Observable<boolean> {
        const surface = this.store.surfaces().find((s) => s.id === surfaceId);
        if (!surface) return of(false);

        if (this.surfaceDeletesInFlight.has(surfaceId)) return of(false);
        this.surfaceDeletesInFlight.add(surfaceId);

        const shared = surface.owner_agent == null;
        // Fetched fresh: the surface may not be the selected one, and a stale or missing count would understate the impact.
        return this.store.loadSurfaceUsage(surfaceId).pipe(
            switchMap((usageRaw) => {
                if (!usageRaw) return of(false);
                const usage = {
                    agents: shared ? surfaceUsageAgentCount(usageRaw) : 0,
                    flows: surfaceUsageFlowCount(usageRaw),
                    chats: 0,
                };
                const dialog = buildDeleteSurfaceDialog(
                    surface,
                    usage,
                    shared,
                    this.recycleBinSettings.retentionDays()
                );
                return this.confirmationDialog
                    .confirm(dialog, { width: DELETE_CONFIRM_DIALOG_WIDTH })
                    .pipe(map((result) => result === true));
            }),
            finalize(() => this.surfaceDeletesInFlight.delete(surfaceId))
        );
    }

    private guardUnsaved(action: () => void): void {
        // An open tool editor saves its pending edits first; only edits it could not save ask before leaving.
        this.tools
            .flushEditor()
            .pipe(
                switchMap((saved) => (saved ? of(true) : this.confirmLeaveUnsavedTool())),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((leave) => {
                if (leave) this.guardUnsavedAgent(action);
            });
    }

    private confirmLeaveUnsavedTool(): Observable<boolean> {
        this.tools.holdEditor(true);
        return this.confirmationDialog
            .confirm({
                title: 'Leave without saving?',
                message: 'Some changes to this tool could not be saved.',
                cautionTitle: 'Attention',
                caution: 'If you leave now, your <strong>changes will be lost</strong>.',
                confirmText: 'Leave',
                cancelText: 'Cancel',
                type: 'warning',
            })
            .pipe(
                map((result) => result === true),
                finalize(() => this.tools.holdEditor(false))
            );
    }

    private guardUnsavedAgent(action: () => void): void {
        if (!this.hasUnsavedChanges()) {
            action();
            return;
        }
        this.leaveAgent().subscribe((leave) => {
            if (leave) action();
        });
    }

    /**
     * True once the agent's edits are saved: the save under way, then what is left, sent as leaving the name field
     * sends it. No dialog for edits that can be saved — it takes the focus, and that blur would save them behind it.
     * A newer leave takes over from one still waiting, which then answers false.
     */
    private leaveAgent(): Observable<boolean> {
        this.leaveStarted.next();
        return this.saveAgentEdits().pipe(
            takeUntil(this.leaveStarted),
            defaultIfEmpty(false),
            tap((left) => {
                if (left) this.editorDirty.set(false);
            }),
            takeUntilDestroyed(this.destroyRef)
        );
    }

    private saveAgentEdits(): Observable<boolean> {
        const saveUnderWay = this.agentSave();
        if (saveUnderWay) {
            this.saveAwaitedByLeave = saveUnderWay;
            return saveUnderWay.pipe(
                // After the result, or when the leave stops waiting first: then a failure is toasted after all.
                finalize(() => {
                    if (this.saveAwaitedByLeave === saveUnderWay) this.saveAwaitedByLeave = null;
                }),
                switchMap((result) =>
                    result.saved ? this.saveEditsTypedMeanwhile() : this.confirmDiscardFailedEdits(result.error)
                )
            );
        }
        const detail = this.agentDetail();
        if (!detail || !this.editorDirty()) return of(true);
        if (!detail.canSave()) return this.confirmDiscardEdits();
        detail.savePendingEdits();
        return this.agentSave() ? this.saveAgentEdits() : of(true);
    }

    /** Sent only after a render: the editor must take in the saved agent first, or a created draft is created again. */
    private saveEditsTypedMeanwhile(): Observable<boolean> {
        if (!this.editorDirty()) return of(true);
        return new Observable<void>((subscriber) => {
            const render = afterNextRender(() => subscriber.next(), { injector: this.injector });
            return () => render.destroy();
        }).pipe(
            take(1),
            switchMap(() => this.saveAgentEdits())
        );
    }

    /** Edits that can't be saved as they are — no name, or one over the limit. Staying points the user at the name. */
    private confirmDiscardEdits(): Observable<boolean> {
        const drafting = this.store.isDraftingAgent();
        return this.askToDiscardEdits(
            drafting ? 'Agent not created' : 'Changes not saved',
            drafting
                ? "This agent hasn't been created yet. Fix the name to save it, or discard it."
                : "These changes can't be saved as they are. Fix the name to save them, or discard them."
        ).pipe(
            tap((leave) => {
                if (!leave) this.agentDetail()?.requireName();
            })
        );
    }

    /** Edits the server rejected. Discard & Leave is the way out when it keeps rejecting them. */
    private confirmDiscardFailedEdits(error: string): Observable<boolean> {
        return this.askToDiscardEdits("Couldn't save your changes", escapeHtml(error));
    }

    /**
     * True to drop the agent's edits and leave. There is no Save: there is nothing the server would take. Saves on blur
     * are held while the dialog is open — it takes the focus, and that blur must not save behind it.
     */
    private askToDiscardEdits(title: string, message: string): Observable<boolean> {
        return defer(() => {
            const detail = this.agentDetail();
            detail?.holdAutosave(true);
            return this.unsavedChangesDialog
                .confirm({
                    title,
                    message,
                    dontSaveText: 'Discard & leave',
                    cancelText: 'Keep editing',
                    type: 'warning',
                    showSave: false,
                })
                .pipe(
                    map((result) => result === UNSAVED_CHANGES_RESULT.dontSave),
                    tap((leave) => {
                        if (leave) detail?.discardEdits();
                    }),
                    finalize(() => detail?.holdAutosave(false))
                );
        });
    }

    private openExplorerAgentDetails({ node, trigger }: ExplorerTreeMenuEvent): void {
        if (node.kind !== 'agent') return;
        const agent = this.store.agents().find((candidate) => candidate.id === node.agentId);
        if (agent) this.authorshipDetailsDialog.open('Agent Details', agent, trigger);
    }
}
