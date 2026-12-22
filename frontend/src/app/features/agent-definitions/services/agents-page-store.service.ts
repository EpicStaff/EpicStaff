import { HttpContext, HttpErrorResponse } from '@angular/common/http';
import { computed, DestroyRef, inject, Injectable, ResourceRef, signal } from '@angular/core';
import { rxResource, takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActionCode, ResourceCode } from '@shared/models';
import { ExportOptionsDialogService } from '@shared/services';
import {
    computeUniqueCopyName,
    computeUniqueName,
    extractApiErrors,
    extractServerMessage,
    fileAccessRefusalMessage,
    movedToRecycleBinMessage,
    showCopyWarnings,
} from '@shared/utils';
import { forkJoin, Observable, of, Subject } from 'rxjs';
import { catchError, debounceTime, groupBy, map, mergeMap, shareReplay, switchMap, tap } from 'rxjs/operators';

import { wasHandledByForbiddenInterceptor } from '../../../core/interceptors/forbidden-interceptor-handled.util';
import { INLINE_FORBIDDEN_CODES } from '../../../core/interceptors/inline-forbidden-codes.context';
import { TransferExportService } from '../../../core/services/transfer-export.service';
import { StartedTransferJob, TransferJobsService } from '../../../core/services/transfer-jobs.service';
import { PermissionsService } from '../../../services/auth/permissions.service';
import { ToastService } from '../../../services/notifications';
import { ImportWithReviewService } from '../../flows/components/import-review-dialog/import-with-review.service';
import { ToolKind } from '../../tools/models/tool-card.model';
import {
    AgentDefaultSurface,
    AgentDefinition,
    AgentInstruction,
    AgentSurfacePlace,
    CreateAgentDefinitionRequest,
    PartialUpdateAgentDefinitionRequest,
} from '../models/agent-definition.model';
import {
    AgentFocus,
    AgentSelection,
    EXPLORER_SECTIONS,
    ExplorerSectionId,
    ExplorerSelection,
    LOCKED_SECTION_COUNT,
    NO_SELECTION,
} from '../models/explorer.model';
import {
    CombinedSurface,
    CreateSurfaceRequest,
    PartialUpdateSurfaceRequest,
    Surface,
    SurfaceSaveError,
    SurfaceStorageItem,
} from '../models/surface.model';
import { categoryToPlace, placeToCategory, SurfaceCategoryId } from '../models/surface-category.model';
import { SurfaceUsage } from '../models/surface-usage.model';
import { BranchTreeNode } from '../models/tree-node.model';
import { ExplorerMultiSelection } from '../utils/explorer-multi-selection';
import { AgentDefinitionsApiService } from './agent-definitions-api.service';
import { AgentLabelsStorageService, SurfaceLabelsStorageService } from './agent-labels-storage.service';
import { LabelScope } from './label-scope';
import { SurfaceCatalogsStore } from './surface-catalogs-store.service';
import { SurfacesApiService } from './surfaces-api.service';

export type SelectedNode = ExplorerSelection;

export interface SurfaceView {
    surface: Surface;
    ownerAgent: AgentDefinition | null;
    readOnly: boolean;
    place: SurfaceCategoryId | null;
    // All places this surface holds under ownerAgent (multi-place). Empty when not agent-owned.
    places: AgentSurfacePlace[];
}

/**
 * How an agent save ended; `error` is the reason to show the user. The store does not show it: only the caller knows
 * whether a toast should, or a dialog of its own.
 */
export type AgentSaveResult = { saved: true } | { saved: false; error: string };

export interface SelectedAgentDoc {
    agent: AgentDefinition;
    instructionIndex: number;
    instruction: AgentInstruction;
}

const HIDDEN_SECTIONS_STORAGE_KEY = 'agents-explorer/hiddenSections';
const OLD_VISIBLE_SECTIONS_STORAGE_KEY = 'agents-explorer/visibleSections';
const SECTION_ORDER_STORAGE_KEY = 'agents-explorer/sectionOrder';

const SURFACE_PATCH_DEBOUNCE_MS = 400;

const INSTRUCTION_LIST_FIELD = 'instruction_list';

function isNode(node: BranchTreeNode | null): node is BranchTreeNode {
    return node !== null;
}

/** A stored list, null when there is none or it is unreadable. */
function readStoredList(key: string): unknown[] | null {
    try {
        const parsed: unknown = JSON.parse(localStorage.getItem(key) ?? 'null');
        return Array.isArray(parsed) ? parsed : null;
    } catch {
        return null;
    }
}

/** The hidden sections are stored, not the shown ones: a section added later shows for everyone. */
function loadHiddenSections(): Set<ExplorerSectionId> {
    const hidden = readStoredList(HIDDEN_SECTIONS_STORAGE_KEY);
    if (hidden) return new Set(EXPLORER_SECTIONS.map((section) => section.id).filter((id) => hidden.includes(id)));
    // Earlier versions stored the sections shown; of today's, Shared Surfaces is the only one they could hide.
    const shown = readStoredList(OLD_VISIBLE_SECTIONS_STORAGE_KEY);
    return new Set(shown && !shown.includes('surfaces') ? ['surfaces'] : []);
}

/** Locked sections first, then the movable ones in their stored order; one the stored order misses goes last. */
function loadSectionOrder(): ExplorerSectionId[] {
    const stored = readStoredList(SECTION_ORDER_STORAGE_KEY) ?? [];
    const position = (id: ExplorerSectionId): number => {
        const index = stored.indexOf(id);
        return index < 0 ? stored.length : index;
    };
    const locked = EXPLORER_SECTIONS.filter((section) => section.locked).map((section) => section.id);
    const movable = EXPLORER_SECTIONS.filter((section) => !section.locked)
        .map((section) => section.id)
        .sort((first, second) => position(first) - position(second));
    return [...locked, ...movable];
}

@Injectable()
export class AgentsPageStore {
    private readonly agentsApi: AgentDefinitionsApiService = inject(AgentDefinitionsApiService);
    private readonly surfacesApi: SurfacesApiService = inject(SurfacesApiService);
    private readonly toast: ToastService = inject(ToastService);
    private readonly catalogs: SurfaceCatalogsStore = inject(SurfaceCatalogsStore);
    private readonly destroyRef = inject(DestroyRef);
    private readonly permissionService = inject(PermissionsService);
    private readonly importWithReview = inject(ImportWithReviewService);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly transferExport = inject(TransferExportService);
    private readonly exportOptionsDialog = inject(ExportOptionsDialogService);

    private readonly pendingSurfacePatch = new Map<number, PartialUpdateSurfaceRequest>();
    private readonly surfacePatch$ = new Subject<number>();

    constructor() {
        this.surfacePatch$
            .pipe(
                groupBy((id) => id),
                mergeMap((group) => group.pipe(debounceTime(SURFACE_PATCH_DEBOUNCE_MS))),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((id) => this.flushSurfacePatch(id));
    }

    readonly agents = signal<AgentDefinition[]>([]);
    readonly surfaces = signal<Surface[]>([]);

    /** The agent label tree and the agents' labels: filter, picker, and optimistic label edits. Keyed by agent id. */
    readonly agentLabels = new LabelScope(inject(AgentLabelsStorageService), {
        items: computed(() => this.agents().map((agent) => ({ key: String(agent.id), labelIds: agent.labels }))),
        setLocal: (labels) =>
            this.agents.update((list) =>
                list.map((agent) => {
                    const next = labels.get(String(agent.id));
                    return next ? { ...agent, labels: next } : agent;
                })
            ),
        save: (key, labelIds) => this.agentsApi.partialUpdate(Number(key), { labels: labelIds }),
        noun: { one: 'agent', many: 'agents' },
    });

    /** The shared-surface label tree (its own) and the shared surfaces' labels. Keyed by surface id. */
    readonly surfaceLabels = new LabelScope(inject(SurfaceLabelsStorageService), {
        items: computed(() =>
            this.sharedSurfaces().map((surface) => ({ key: String(surface.id), labelIds: surface.labels }))
        ),
        setLocal: (labels) =>
            this.surfaces.update((list) =>
                list.map((surface) => {
                    const next = labels.get(String(surface.id));
                    return next ? { ...surface, labels: next } : surface;
                })
            ),
        save: (key, labelIds) => this.surfacesApi.partialUpdate(Number(key), { labels: labelIds }),
        noun: { one: 'shared surface', many: 'shared surfaces' },
    });
    readonly loading = signal<boolean>(false);
    readonly agentsError = signal<string | null>(null);
    readonly surfacesError = signal<string | null>(null);
    readonly saving = signal<boolean>(false);
    readonly agentSaveErrorTick = signal<number>(0);
    // Bumped when a specific surface's save fails; carries the surface id so only that
    // surface's card reverts its optimistic fields (a global tick would revert siblings too).
    readonly surfaceSaveError = signal<SurfaceSaveError | null>(null);
    readonly surfaceCreateErrorTick = signal<number>(0);
    private surfaceErrorTick = 0;
    // Monotonic per-surface version; a late resync getById is dropped if a newer save or
    // resync bumped it in the meantime (prevents a stale snapshot clobbering a fresh success).
    private readonly surfaceVersion = new Map<number, number>();
    readonly search = signal<string>('');
    readonly selectedNode = signal<ExplorerSelection>(NO_SELECTION);
    readonly showSidebar = signal<boolean>(true);

    /** Without it the page is there for its Tools only. */
    readonly canReadAgents = computed<boolean>(() => this.permissionService.can(ResourceCode.Agents, ActionCode.Read));

    readonly expandedSections = signal<Set<ExplorerSectionId>>(new Set([this.canReadAgents() ? 'agents' : 'tools']));

    private readonly hiddenSections = signal<ReadonlySet<ExplorerSectionId>>(loadHiddenSections());
    /** Top to bottom, every section (shown or not); the Sections window reorders it. */
    readonly sectionOrder = signal<ExplorerSectionId[]>(loadSectionOrder());
    /** The sections this user may see, in order; Shared Surfaces come with the agents that use them. */
    readonly availableSections = computed<ExplorerSectionId[]>(() =>
        this.sectionOrder().filter((id) => {
            const resource = EXPLORER_SECTIONS.find((section) => section.id === id)?.resourceCode;
            return (
                resource !== undefined &&
                (id === 'tools' || this.canReadAgents()) &&
                this.permissionService.can(resource, ActionCode.Read)
            );
        })
    );
    readonly visibleSections = computed<Set<ExplorerSectionId>>(
        () => new Set(this.availableSections().filter((id) => id === 'agents' || !this.hiddenSections().has(id)))
    );

    readonly agentExportMode = signal<boolean>(false);
    readonly selectedAgentIds = signal<Set<number>>(new Set());
    readonly selectedAgentCount = computed<number>(() => this.selectedAgentIds().size);
    readonly allAgentsSelected = computed<boolean>(() => {
        const agents = this.agents();
        const selected = this.selectedAgentIds();
        return agents.length > 0 && agents.every((a) => selected.has(a.id));
    });

    private readonly searchQuery = computed<string>(() => this.search().trim().toLowerCase());

    readonly visibleSectionsCount = computed<number>(() => this.visibleSections().size);

    isSectionVisible(id: ExplorerSectionId): boolean {
        return this.visibleSections().has(id);
    }

    isSectionExpanded(id: ExplorerSectionId): boolean {
        return this.expandedSections().has(id);
    }

    toggleSection(id: ExplorerSectionId): void {
        this.expandedSections.update((set) => {
            const next = new Set(set);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
        });
    }

    setVisibleSections(ids: Set<ExplorerSectionId>): void {
        const hidden = new Set(this.hiddenSections());
        for (const id of this.availableSections()) {
            if (ids.has(id)) hidden.delete(id);
            else hidden.add(id);
        }
        this.saveHiddenSections(hidden);
    }

    /** Moves a section to `index` among the available ones; a locked section stays put and nothing moves above one. Persists per browser. */
    moveSection(id: ExplorerSectionId, index: number): void {
        const available = this.availableSections();
        const from = available.indexOf(id);
        const to = Math.min(Math.max(index, LOCKED_SECTION_COUNT), available.length - 1);
        if (from < LOCKED_SECTION_COUNT || from === to) return;
        const next = available.filter((sectionId) => sectionId !== id);
        next.splice(to, 0, id);
        // The window lists only the available ones; the others go after them.
        next.push(...this.sectionOrder().filter((sectionId) => !next.includes(sectionId)));
        this.sectionOrder.set(next);
        try {
            localStorage.setItem(SECTION_ORDER_STORAGE_KEY, JSON.stringify(next));
        } catch {}
    }

    private saveHiddenSections(hidden: ReadonlySet<ExplorerSectionId>): void {
        this.hiddenSections.set(hidden);
        try {
            localStorage.setItem(HIDDEN_SECTIONS_STORAGE_KEY, JSON.stringify([...hidden]));
        } catch {}
    }

    readonly selectedAgent = computed<AgentDefinition | null>(() => {
        const s = this.selectedNode();
        if (s.kind !== 'agent') return null;
        return this.agents().find((a) => a.id === s.id) ?? null;
    });

    readonly selectedSurface = computed<Surface | null>(() => {
        const s = this.selectedNode();
        if (s.kind !== 'surface') return null;
        return this.surfaces().find((sf) => sf.id === s.id) ?? null;
    });

    readonly selectedSurfaceView = computed<SurfaceView | null>(() => {
        const s = this.selectedNode();
        if (s.kind !== 'surface') return null;
        const surface = this.surfaces().find((sf) => sf.id === s.id);
        if (!surface) return null;
        const ownerAgent = s.ownerAgentId != null ? (this.agents().find((a) => a.id === s.ownerAgentId) ?? null) : null;
        const isShared = this.isSurfaceShared(surface.id);
        const readOnly = isShared && ownerAgent != null;
        const rows = ownerAgent?.default_surfaces.filter((ds) => ds.surface === surface.id) ?? [];
        const places = rows.map((ds) => ds.place);
        const place = rows.length ? placeToCategory(rows[0].place) : null;
        return { surface, ownerAgent, readOnly, place, places };
    });

    /** A new object on every agent selection, so re-selecting the same agent re-applies its focus. */
    readonly selectedAgentFocus = computed<AgentSelection | null>(() => {
        const s = this.selectedNode();
        return s.kind === 'agent' ? s : null;
    });

    readonly isDraftingAgent = computed<boolean>(() => this.selectedNode().kind === 'draft-agent');

    /** Counts Create agent starts: a new number is a new, empty draft, even when one was already open. */
    private readonly agentDraftSequence = signal<number>(0);
    readonly agentDraftId = this.agentDraftSequence.asReadonly();

    /** The agent the latest Create agent draft was saved as; null until one is, and again once another draft begins. */
    private readonly agentCreatedFromDraftId = signal<number | null>(null);

    /** Whether the agent shown is the one the latest Create agent draft was saved as. */
    readonly isSelectedAgentFromLatestDraft = computed<boolean>(() => {
        const agent = this.selectedAgent();
        return agent !== null && agent.id === this.agentCreatedFromDraftId();
    });

    readonly isDraftingSurface = computed<boolean>(() => this.selectedNode().kind === 'draft-surface');

    /** Null when the selected instruction no longer exists (agent deleted, list shortened). */
    readonly selectedAgentDoc = computed<SelectedAgentDoc | null>(() => {
        const s = this.selectedNode();
        if (s.kind !== 'agent-doc') return null;
        const agent = this.agents().find((a) => a.id === s.id);
        const instruction = agent?.instruction_list[s.instructionIndex];
        return agent && instruction ? { agent, instructionIndex: s.instructionIndex, instruction } : null;
    });

    // A failed instruction_list save, kept per agent so it is shown inline under that agent's list only.
    private readonly instructionListError = signal<{ agentId: number; message: string } | null>(null);

    // Agents with an instruction_list save in flight: the last server-confirmed list and the edit queued behind it.
    private readonly instructionSaves = new Map<
        number,
        { confirmed: AgentInstruction[]; pending: AgentInstruction[] | null }
    >();

    readonly selectedAgentInstructionListError = computed<string | null>(() => {
        const error = this.instructionListError();
        return error && error.agentId === this.selectedAgent()?.id ? error.message : null;
    });

    readonly sharedSurfaceIdSet = computed<ReadonlySet<number>>(
        () =>
            new Set(
                this.surfaces()
                    .filter((s) => s.owner_agent == null)
                    .map((s) => s.id)
            )
    );

    isSurfaceShared(id: number): boolean {
        return this.sharedSurfaceIdSet().has(id);
    }

    /**
     * PATCH the whole ordered list (add / rename / reorder / delete all go through here).
     *
     * The list is applied locally at once, so an instruction opened right after creation exists and the
     * next edit builds on it. Saves of one agent run one at a time; edits made meanwhile collapse into
     * the next request, so the server applies them in order. On failure the list returns to the last
     * server-confirmed one. Validation errors on `instruction_list` (e.g. a duplicate name) are shown
     * inline under the list; anything else is toasted.
     */
    updateInstructionList(agentId: number, instructionList: AgentInstruction[]): void {
        const agent = this.agents().find((a) => a.id === agentId);
        if (!agent) return;
        this.instructionListError.set(null);
        const queued = this.instructionSaves.get(agentId);
        if (queued) {
            queued.pending = instructionList;
        } else {
            this.instructionSaves.set(agentId, { confirmed: agent.instruction_list, pending: null });
            this.sendInstructionList(agentId, instructionList);
        }
        this.setInstructionList(agentId, instructionList);
    }

    private sendInstructionList(agentId: number, instructionList: AgentInstruction[]): void {
        this.saving.set(true);
        this.agentsApi.partialUpdate(agentId, { instruction_list: instructionList }).subscribe({
            next: (updated) => {
                const queued = this.instructionSaves.get(agentId);
                if (queued?.pending) {
                    queued.confirmed = updated.instruction_list;
                    const next = queued.pending;
                    queued.pending = null;
                    this.replaceAgent(updated);
                    this.sendInstructionList(agentId, next);
                    return;
                }
                this.instructionSaves.delete(agentId);
                this.replaceAgent(updated);
                this.saving.set(false);
            },
            error: (err) => {
                const confirmed = this.instructionSaves.get(agentId)?.confirmed;
                this.instructionSaves.delete(agentId);
                if (confirmed) this.setInstructionList(agentId, confirmed);
                this.saving.set(false);
                const message = this.extractInstructionListError(err);
                if (message) this.instructionListError.set({ agentId, message });
                else this.toast.error(this.extractError(err, 'Failed to save instructions'));
            },
        });
    }

    private setInstructionList(agentId: number, instructionList: AgentInstruction[]): void {
        this.agents.update((list) =>
            list.map((a) => (a.id === agentId ? { ...a, instruction_list: instructionList } : a))
        );
    }

    /** Puts a server response in place, keeping the local instruction list while its saves are still queued. */
    private replaceAgent(updated: AgentDefinition): void {
        const keepLocalList = this.instructionSaves.has(updated.id);
        this.agents.update((list) =>
            list.map((a) =>
                a.id === updated.id
                    ? keepLocalList
                        ? { ...updated, instruction_list: a.instruction_list }
                        : updated
                    : a
            )
        );
    }

    updateInstructionContent(agentId: number, instructionIndex: number, content: string): void {
        const agent = this.agents().find((a) => a.id === agentId);
        const current = agent?.instruction_list[instructionIndex];
        if (!agent || !current || current.content === content) return;
        this.updateInstructionList(
            agentId,
            agent.instruction_list.map((instruction, index) =>
                index === instructionIndex ? { ...instruction, content } : instruction
            )
        );
    }

    selectAgent(id: number, focus: AgentFocus = 'all'): void {
        this.instructionListError.set(null);
        this.selectedNode.set({ kind: 'agent', id, focus });
    }

    selectAgentInstructions(id: number): void {
        this.selectAgent(id, 'instructions');
    }

    selectSurface(id: number, ownerAgentId?: number): void {
        this.selectedNode.set({ kind: 'surface', id, ownerAgentId });
    }

    selectAgentSurfaces(id: number): void {
        this.selectAgent(id, 'surfaces');
    }

    selectAgentDoc(id: number, instructionIndex: number): void {
        this.selectedNode.set({ kind: 'agent-doc', id, instructionIndex });
    }

    openSharedSurfaceSource(id: number): void {
        this.revealSection('surfaces');
        this.selectSurface(id);
    }

    /** Shows the section, even one the Sections window hid, and expands it. */
    revealSection(id: ExplorerSectionId): void {
        this.setVisibleSections(new Set([...this.visibleSections(), id]));
        this.expandedSections.update((set) => {
            if (set.has(id)) return set;
            const next = new Set(set);
            next.add(id);
            return next;
        });
    }

    selectDraftTool(toolKind: ToolKind, labelIds: number[]): void {
        this.selectedNode.set({ kind: 'draft-tool', toolKind, labelIds });
    }

    selectTool(toolKind: ToolKind, id: number): void {
        this.selectedNode.set({ kind: 'tool', toolKind, id });
    }

    clearSelection(): void {
        this.selectedNode.set(NO_SELECTION);
    }

    setSearch(q: string): void {
        this.search.set(q);
    }

    toggleSidebar(): void {
        this.showSidebar.update((v) => !v);
    }

    private readonly selectedSurfaceId = computed<number | null>(() => this.selectedSurfaceView()?.surface.id ?? null);

    /** Which agents hold the selected surface, and where: when that changes, the usage the server reports changes. */
    private readonly selectedSurfaceHolders = computed<string>(() => {
        const surfaceId = this.selectedSurfaceId();
        return this.agents()
            .flatMap((agent) =>
                agent.default_surfaces
                    .filter((defaultSurface) => defaultSurface.surface === surfaceId)
                    .map((defaultSurface) => `${agent.id}:${defaultSurface.place}`)
            )
            .sort()
            .join(',');
    });

    /** What uses the selected surface, from the server. A new selection cancels the request still in flight. */
    readonly selectedSurfaceUsage = rxResource({
        params: () => {
            const surfaceId = this.selectedSurfaceId();
            return surfaceId === null ? undefined : { surfaceId, holders: this.selectedSurfaceHolders() };
        },
        stream: ({ params }) => this.surfacesApi.getUsage(params.surfaceId),
    });

    private readonly usageDialogSurfaceId = signal<number | null>(null);

    private readonly usageDialogResource = rxResource({
        params: () => this.usageDialogSurfaceId() ?? undefined,
        stream: ({ params: surfaceId }) => this.surfacesApi.getUsage(surfaceId),
    });

    /** Live usage of any surface, for the dialog opened from a card; fetched afresh on every call. */
    openSurfaceUsage(surfaceId: number): ResourceRef<SurfaceUsage | undefined> {
        if (this.usageDialogSurfaceId() === surfaceId) {
            this.usageDialogResource.reload();
        } else {
            this.usageDialogSurfaceId.set(surfaceId);
        }
        return this.usageDialogResource;
    }

    /** Stops holding the usage of the surface the dialog showed. */
    closeSurfaceUsage(): void {
        this.usageDialogSurfaceId.set(null);
    }

    /** Null after a failed load, which is reported to the user. */
    loadSurfaceUsage(surfaceId: number): Observable<SurfaceUsage | null> {
        return this.surfacesApi.getUsage(surfaceId).pipe(
            catchError((err) => {
                this.toast.error(this.extractError(err, 'Failed to load where this surface is used'));
                return of(null);
            })
        );
    }

    readonly sharedSurfaces = computed<Surface[]>(() => this.surfaces().filter((s) => s.owner_agent == null));

    readonly surfacesByAgent = computed<Map<number, Surface[]>>(() => {
        const byId = new Map(this.surfaces().map((s) => [s.id, s]));
        const map = new Map<number, Surface[]>();
        for (const a of this.agents()) {
            const seen = new Set<number>();
            const list: Surface[] = [];
            for (const ds of a.default_surfaces) {
                if (seen.has(ds.surface)) continue;
                const surface = byId.get(ds.surface);
                if (!surface) continue;
                seen.add(ds.surface);
                list.push(surface);
            }
            if (list.length) map.set(a.id, list);
        }
        return map;
    });

    /** Agents picked with Ctrl/Cmd + click or Shift + click, keyed `agent:<id>`, in the section's order. */
    readonly agentMultiSelection = new ExplorerMultiSelection(() => this.rowKeys(this.agentsTree()));

    /** Shared surfaces picked with Ctrl/Cmd + click or Shift + click, keyed `surface:<id>`, in the section's order. */
    readonly surfaceMultiSelection = new ExplorerMultiSelection(() => this.rowKeys(this.surfacesTree()));

    /**
     * The agents the section's actions apply to: the multi-selected ones now shown (not those a filter or the search
     * hides), or else the agent open in the detail pane.
     */
    readonly actionAgentIds = computed<number[]>(() => {
        const ids = this.shownSelectedIds(this.agentsTree(), this.agentMultiSelection);
        if (ids.length > 0) return ids;
        const open = this.selectedNode();
        return open.kind === 'agent' ? [open.id] : [];
    });

    /** The same for shared surfaces. */
    readonly actionSurfaceIds = computed<number[]>(() => {
        const ids = this.shownSelectedIds(this.surfacesTree(), this.surfaceMultiSelection);
        if (ids.length > 0) return ids;
        const open = this.selectedNode();
        return open.kind === 'surface' && open.ownerAgentId == null ? [open.id] : [];
    });

    private shownSelectedIds(nodes: BranchTreeNode[], selection: ExplorerMultiSelection): number[] {
        return this.rowKeys(nodes)
            .filter((key) => selection.has(key))
            .map((key) => Number(key.split(':')[1]));
    }

    /** A section's agent or shared-surface rows in display order. */
    private rowKeys(nodes: BranchTreeNode[]): string[] {
        return nodes.flatMap((node) => {
            if (node.kind === 'agent') return [`agent:${node.agentId}`];
            if (node.kind === 'surface' && node.ownerAgentId == null) return [`surface:${node.surfaceId}`];
            return [];
        });
    }

    /** The Agents section: the agents the label filter and the search leave. */
    readonly agentsTree = computed<BranchTreeNode[]>(() => {
        const query = this.searchQuery();
        const matches = this.agentLabels.matches();
        return this.agents()
            .filter((agent) => matches(agent.labels))
            .map((agent) => this.agentNode(agent, query))
            .filter(isNode);
    });

    /** The Shared Surfaces section: the shared surfaces the label filter and the search leave. */
    readonly surfacesTree = computed<BranchTreeNode[]>(() => {
        const query = this.searchQuery();
        const matches = this.surfaceLabels.matches();
        return this.sharedSurfaces()
            .filter((surface) => matches(surface.labels))
            .map((surface) => this.sharedSurfaceNode(surface, query))
            .filter(isNode);
    });

    /** The agent's tree row, or null when neither it nor any of its documents or surfaces match `query`. */
    private agentNode(agent: AgentDefinition, query: string): BranchTreeNode | null {
        const matchLabel = (label: string) => !query || label.toLowerCase().includes(query);
        const agentMatches = matchLabel(agent.name);
        const ownSurfaces: BranchTreeNode[] = (this.surfacesByAgent().get(agent.id) ?? [])
            .filter((s) => agentMatches || matchLabel(s.name))
            .map((s) => ({
                kind: 'surface',
                surfaceId: s.id,
                label: s.name,
                locked: !this.isSurfaceShared(s.id),
                shared: this.isSurfaceShared(s.id),
                ownerAgentId: agent.id,
            }));

        const instructionDocs: BranchTreeNode[] = agent.instruction_list
            .map((instruction, instructionIndex) => ({
                kind: 'agent-doc' as const,
                agentId: agent.id,
                instructionIndex,
                label: instruction.name,
            }))
            .filter((doc) => agentMatches || matchLabel(doc.label));

        if (!agentMatches && ownSurfaces.length + instructionDocs.length === 0) return null;

        const children: BranchTreeNode[] = [];
        if (instructionDocs.length) {
            children.push({
                kind: 'group',
                id: `agent:${agent.id}:instructions`,
                label: 'Instructions',
                icon: 'folder-storage',
                children: instructionDocs,
                defaultExpanded: false,
            });
        }
        // Add surface node if permitted
        if (this.permissionService.can(ResourceCode.Surfaces, ActionCode.Read)) {
            children.push({
                kind: 'group',
                id: `agent:${agent.id}:surfaces`,
                label: 'Surfaces',
                icon: 'surfaces-tab',
                children: ownSurfaces,
                defaultExpanded: false,
            });
        }

        return { kind: 'agent', agentId: agent.id, label: agent.name, children };
    }

    private sharedSurfaceNode(surface: Surface, query: string): BranchTreeNode | null {
        if (query && !surface.name.toLowerCase().includes(query)) return null;
        return { kind: 'surface', surfaceId: surface.id, label: surface.name, locked: false };
    }

    load(): void {
        // Shared surfaces show only beside agents, so nothing here is for someone who may not read agents.
        if (!this.canReadAgents()) {
            this.loading.set(false);
            return;
        }
        this.loading.set(true);
        this.agentsError.set(null);
        this.surfacesError.set(null);

        const agents$ = this.agentsApi.getAgentDefinitions().pipe(
            catchError((err) => {
                this.agentsError.set(this.extractError(err, 'Failed to load agents'));
                return of<AgentDefinition[]>([]);
            })
        );
        const surfaces$ = this.surfacesApi.getSurfaces().pipe(
            catchError((err) => {
                this.surfacesError.set(this.extractError(err, 'Failed to load surfaces'));
                return of<Surface[]>([]);
            })
        );

        // Fetched fresh with the items, so the label filter and the label fields are complete on first paint.
        this.agentLabels.load(true);
        this.surfaceLabels.load(true);

        forkJoin({ agents: agents$, surfaces: surfaces$ }).subscribe(({ agents, surfaces }) => {
            this.agents.set(Array.isArray(agents) ? agents : []);
            this.surfaces.set(Array.isArray(surfaces) ? surfaces : []);
            this.loading.set(false);
        });
    }

    retryAgents(): void {
        this.agentsError.set(null);
        this.agentsApi
            .getAgentDefinitions()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (agents) => this.agents.set(Array.isArray(agents) ? agents : []),
                error: (err) => this.agentsError.set(this.extractError(err, 'Failed to load agents')),
            });
    }

    reloadSurfaces(): void {
        this.surfacesError.set(null);
        this.surfacesApi
            .getSurfaces()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (surfaces) => this.surfaces.set(Array.isArray(surfaces) ? surfaces : []),
                error: (err) => this.surfacesError.set(this.extractError(err, 'Failed to load surfaces')),
            });
    }

    combineSurfaces(surfaceIds: number[]): Observable<CombinedSurface | null> {
        return this.surfacesApi.combine(surfaceIds).pipe(
            catchError((err) => {
                this.toast.error(this.extractError(err, 'Failed to combine surfaces'));
                return of(null);
            })
        );
    }

    /** Opens the new-surface form; the surface gets the labels ticked in the Shared Surfaces filter. */
    beginCreateSurface(): void {
        this.selectedNode.set({ kind: 'draft-surface', id: null, labelIds: this.surfaceLabels.filterLabelIds() });
    }

    /** Opens the new-agent form; the agent gets the labels ticked in the Agents filter. */
    beginCreateAgent(): void {
        this.agentCreatedFromDraftId.set(null);
        this.agentDraftSequence.update((sequence) => sequence + 1);
        this.selectedNode.set({ kind: 'draft-agent', id: null, labelIds: this.agentLabels.filterLabelIds() });
    }

    /** The labels the agent or shared surface being drafted will get. */
    readonly draftLabelIds = computed<number[]>(() => {
        const selection = this.selectedNode();
        return selection.kind === 'draft-agent' || selection.kind === 'draft-surface' ? selection.labelIds : [];
    });

    cancelDraft(): void {
        const s = this.selectedNode();
        if (s.kind === 'draft-agent' || s.kind === 'draft-surface') {
            this.clearSelection();
        }
    }

    makeSurfaceShared(id: number): void {
        const surface = this.surfaces().find((s) => s.id === id);
        const ownerAgentId = surface?.owner_agent ?? null;
        const agent = ownerAgentId != null ? this.agents().find((a) => a.id === ownerAgentId) : undefined;

        if (!agent) {
            this.updateSurface(id, { owner_agent: null });
            return;
        }

        const hasRow = agent.default_surfaces.some((ds) => ds.surface === id);
        const nextDefaultSurfaces: AgentDefaultSurface[] = hasRow
            ? agent.default_surfaces
            : [...agent.default_surfaces, { surface: id, place: 'all' }];

        this.patchAgentDefaultSurfaces(agent.id, nextDefaultSurfaces, undefined, () =>
            this.updateSurface(id, { owner_agent: null })
        );
    }

    attachSharedSurfaceToAgent(surfaceId: number, agentId: number, category?: SurfaceCategoryId): void {
        this.assignSurfaceToAgent(surfaceId, agentId, category ? categoryToPlace(category) : 'all');
    }

    setSharedSurfacesInCategory(surfaceIds: number[], agentId: number, category: SurfaceCategoryId): void {
        const agent = this.agents().find((a) => a.id === agentId);
        if (!agent) return;

        const place = categoryToPlace(category);
        const shared = this.sharedSurfaceIdSet();
        const wanted = new Set(surfaceIds);
        const rows: AgentDefaultSurface[] = [];

        for (const ds of agent.default_surfaces) {
            if (!shared.has(ds.surface)) {
                rows.push(ds);
                continue;
            }
            if (ds.place === place) {
                if (wanted.has(ds.surface)) rows.push(ds);
                continue;
            }
            if (place !== 'all' && ds.place === 'all' && wanted.has(ds.surface)) continue;
            rows.push(ds);
        }

        for (const surfaceId of wanted) {
            if (!shared.has(surfaceId)) continue;
            if (rows.some((ds) => ds.surface === surfaceId && ds.place === place)) continue;
            if (place === 'all') {
                const kept = rows.filter((ds) => ds.surface !== surfaceId);
                rows.length = 0;
                rows.push(...kept);
            }
            rows.push({ surface: surfaceId, place });
        }

        const key = (list: AgentDefaultSurface[]) =>
            list
                .map((ds) => `${ds.surface}:${ds.place}`)
                .sort()
                .join('|');
        if (key(rows) === key(agent.default_surfaces)) return;
        this.patchAgentDefaultSurfaces(agentId, rows);
    }

    dropSharedSurfaceOnAgent(surfaceId: number, agentId: number, category?: SurfaceCategoryId): void {
        const agent = this.agents().find((a) => a.id === agentId);
        if (!agent) return;
        // Tree-drop (no category ⇒ 'all'): don't silently promote an already-placed surface to
        // everywhere — keep the "already attached" guard when no target place is specified.
        if (!category && agent.default_surfaces.some((ds) => ds.surface === surfaceId)) {
            const name = this.surfaces().find((s) => s.id === surfaceId)?.name ?? 'Surface';
            this.toast.info(`"${name}" is already attached to "${agent.name}"`);
            return;
        }
        this.assignSurfaceToAgent(surfaceId, agentId, category ? categoryToPlace(category) : 'all');
    }

    // Add one place to a surface, upholding the invariant (one 'all' XOR a subset of concretes).
    private assignSurfaceToAgent(surfaceId: number, agentId: number, place: AgentSurfacePlace): void {
        const agent = this.agents().find((a) => a.id === agentId);
        if (!agent) return;
        const rows = agent.default_surfaces.filter((ds) => ds.surface === surfaceId);
        const others = agent.default_surfaces.filter((ds) => ds.surface !== surfaceId);

        if (place === 'all') {
            // Everywhere replaces any concrete rows.
            if (rows.length === 1 && rows[0].place === 'all') return;
            this.patchAgentDefaultSurfaces(agentId, [...others, { surface: surfaceId, place: 'all' }]);
            return;
        }
        // Adding a concrete place.
        if (rows.some((ds) => ds.place === 'all')) {
            const name = this.surfaces().find((s) => s.id === surfaceId)?.name ?? 'Surface';
            this.toast.info(`"${name}" is already available everywhere`);
            return;
        }
        if (rows.some((ds) => ds.place === place)) return;
        this.patchAgentDefaultSurfaces(agentId, [...agent.default_surfaces, { surface: surfaceId, place }]);
    }

    // Set the exact place-set for a surface (checkbox control / DnD move-instance). Upholds the
    // invariant: 'all' present ⇒ a single 'all' row; else one row per concrete place; empty ⇒ no-op.
    setSurfacePlaces(surfaceId: number, agentId: number, places: AgentSurfacePlace[]): void {
        const agent = this.agents().find((a) => a.id === agentId);
        if (!agent) return;
        const others = agent.default_surfaces.filter((ds) => ds.surface !== surfaceId);
        let rows: AgentDefaultSurface[];
        if (places.includes('all')) {
            rows = [{ surface: surfaceId, place: 'all' }];
        } else {
            const concretes = [...new Set(places)].filter((p) => p !== 'all');
            if (concretes.length === 0) return;
            rows = concretes.map((place) => ({ surface: surfaceId, place }));
        }
        this.patchAgentDefaultSurfaces(agentId, [...others, ...rows]);
    }

    moveSurfacePlace(surfaceId: number, agentId: number, category: SurfaceCategoryId): void {
        const agent = this.agents().find((a) => a.id === agentId);
        if (!agent) return;
        const place = categoryToPlace(category);
        const others = agent.default_surfaces.filter((ds) => ds.surface !== surfaceId);
        const next: AgentDefaultSurface[] = [...others, { surface: surfaceId, place }];
        this.patchAgentDefaultSurfaces(agentId, next);
    }

    detachSurfaceFromAgent(surfaceId: number, agentId: number): void {
        const agent = this.agents().find((a) => a.id === agentId);
        if (!agent) return;
        const next = agent.default_surfaces.filter((ds) => ds.surface !== surfaceId);
        this.patchAgentDefaultSurfaces(agentId, next, undefined, () => this.selectAgentSurfaces(agentId));
    }

    duplicateSurface(id: number): void {
        const src = this.surfaces().find((s) => s.id === id);
        if (!src) return;
        const existingNames = this.surfaces().map((s) => s.name);
        const ownerAgentId = src.owner_agent;
        // Only mirror the source's place when it actually has a default_surfaces
        // entry; otherwise leave the copy wherever the backend assigns it (don't
        // force a category from a missing entry).
        const srcPlace =
            ownerAgentId != null
                ? this.agents()
                      .find((a) => a.id === ownerAgentId)
                      ?.default_surfaces.find((ds) => ds.surface === src.id)?.place
                : undefined;
        const srcCategory = srcPlace != null ? placeToCategory(srcPlace) : null;
        const storageItems = copyableStorageItems(src);
        this.createSurface(
            {
                name: computeUniqueCopyName(src.name, existingNames),
                instructions: src.instructions,
                owner_agent: src.owner_agent,
                // A shared copy keeps the source's labels; the backend rejects labels on an owned surface.
                labels: src.owner_agent == null ? src.labels : [],
                python_tools: src.python_tools,
                mcp_tools: src.mcp_tools,
                storage_items: storageItems,
                knowledge: src.knowledge,
            },
            'Surface duplicated',
            (created) => {
                this.reportHiddenFilesNotCopied(storageItems.length < src.storage_items.length);
                if (ownerAgentId == null) return;
                this.afterAgentSurfaceChange(ownerAgentId, () => {
                    if (srcCategory != null && srcCategory !== 'every-place') {
                        this.moveSurfacePlace(created.id, ownerAgentId, srcCategory);
                    }
                    this.selectAgentSurfaces(ownerAgentId);
                });
            },
            src.id
        );
    }

    makeAgentSpecificCopy(surfaceId: number, agentId: number): void {
        const src = this.surfaces().find((s) => s.id === surfaceId);
        if (!src) return;
        const existingNames = this.surfaces().map((s) => s.name);
        const storageItems = copyableStorageItems(src);
        this.createSurface(
            {
                name: computeUniqueCopyName(src.name, existingNames),
                instructions: src.instructions,
                owner_agent: agentId,
                python_tools: src.python_tools,
                mcp_tools: src.mcp_tools,
                storage_items: storageItems,
                knowledge: src.knowledge,
            },
            'Agent-specific copy created',
            () => {
                this.reportHiddenFilesNotCopied(storageItems.length < src.storage_items.length);
                this.afterAgentSurfaceChange(agentId, () => this.selectAgentSurfaces(agentId));
            },
            src.id
        );
    }

    saveNewSurface(body: CreateSurfaceRequest): void {
        const draft = this.selectedNode();
        const labels = draft.kind === 'draft-surface' ? draft.labelIds : [];
        this.createSurface({ ...body, owner_agent: null, labels }, 'Surface created', (created) =>
            this.selectSurface(created.id)
        );
    }

    createSurfaceForAgent(
        agentId: number,
        body: CreateSurfaceRequest,
        category: SurfaceCategoryId = 'every-place'
    ): void {
        this.createSurface({ ...body, owner_agent: agentId }, 'Surface created', (created) =>
            this.afterAgentSurfaceChange(agentId, () => {
                if (category !== 'every-place') this.moveSurfacePlace(created.id, agentId, category);
            })
        );
    }

    /**
     * `refusalSurfaceId`: the card that tells a file access refusal above its file list: the source surface of a
     * copy, or null for the draft card of a new surface.
     */
    private createSurface(
        body: CreateSurfaceRequest,
        successMsg: string,
        onCreated?: (s: Surface) => void,
        refusalSurfaceId: number | null = null
    ): void {
        const trimmed = (body.name ?? '').trim();
        if (!trimmed) {
            this.toast.error('Surface name is required');
            return;
        }
        this.saving.set(true);
        const context = fileAccessSaveContext(body);
        this.surfacesApi.create({ ...body, name: trimmed }, context).subscribe({
            next: (created) => {
                this.surfaces.update((list) => [...list, created]);
                this.saving.set(false);
                onCreated?.(created);
                this.toast.success(successMsg);
            },
            error: (err) => {
                this.saving.set(false);
                this.surfaceCreateErrorTick.update((n) => n + 1);
                const fileAccessRefusal = touchesFileAccess(context) ? fileAccessRefusalMessage(err) : null;
                if (fileAccessRefusal) {
                    this.surfaceSaveError.set({
                        surfaceId: refusalSurfaceId,
                        tick: ++this.surfaceErrorTick,
                        fileAccessRefusal,
                    });
                } else if (!wasHandledByForbiddenInterceptor(err, context)) {
                    this.toast.error(this.extractError(err, 'Failed to create surface'));
                }
            },
        });
    }

    /** A copy leaves out the rows of files the copier can't see (that access is not theirs to hand on): told once. */
    private reportHiddenFilesNotCopied(hasHiddenFiles: boolean): void {
        if (!hasHiddenFiles) return;
        this.toast.warning("Some files you don't have access to were not copied");
    }

    private patchAgentDefaultSurfaces(
        agentId: number,
        next: AgentDefaultSurface[],
        successMsg?: string,
        onDone?: () => void
    ): void {
        this.saving.set(true);
        this.agentsApi.partialUpdate(agentId, { default_surfaces: next }).subscribe({
            next: (updated) => {
                this.replaceAgent(updated);
                this.saving.set(false);
                if (successMsg) this.toast.success(successMsg);
                onDone?.();
            },
            error: (err) => {
                this.saving.set(false);
                this.toast.error(this.extractError(err, 'Failed to update agent surfaces'));
            },
        });
    }

    private afterAgentSurfaceChange(agentId: number, onDone?: () => void): void {
        this.agentsApi.getById(agentId).subscribe({
            next: (agent) => {
                this.replaceAgent(agent);
                onDone?.();
            },
            error: () => onDone?.(),
        });
    }

    saveNewAgent(body: CreateAgentDefinitionRequest, openFirstInstruction = false): Observable<AgentSaveResult> {
        let trimmed = (body.name ?? '').trim();
        if (!trimmed) {
            if (!openFirstInstruction) return of({ saved: false, error: 'Agent name is required' });
            trimmed = computeUniqueName(
                'Untitled Agent',
                this.agents().map((a) => a.name)
            );
        }
        const draft = this.selectedNode();
        const labels = draft.kind === 'draft-agent' ? draft.labelIds : [];
        return this.runAgentSave(
            this.agentsApi.create({ ...body, name: trimmed, labels }),
            (created) => {
                this.agents.update((list) => [...list, created]);
                this.agentCreatedFromDraftId.set(created.id);
                if (openFirstInstruction) {
                    this.selectAgentDoc(created.id, 0);
                } else {
                    this.selectAgent(created.id);
                }
                this.toast.success('Agent created');
            },
            'Failed to create agent'
        );
    }

    updateAgent(id: number, patch: PartialUpdateAgentDefinitionRequest): Observable<AgentSaveResult> {
        return this.runAgentSave(
            this.agentsApi.partialUpdate(id, patch),
            (updated) => this.replaceAgent(updated),
            'Failed to save agent'
        );
    }

    /** Sends the request at once; the result replays to whoever waits on it later, who reports a failure. */
    private runAgentSave(
        request: Observable<AgentDefinition>,
        onSaved: (agent: AgentDefinition) => void,
        failure: string
    ): Observable<AgentSaveResult> {
        this.saving.set(true);
        const outcome = request.pipe(
            map((agent): AgentSaveResult => {
                onSaved(agent);
                this.saving.set(false);
                return { saved: true };
            }),
            catchError((err: unknown) => {
                const error = this.extractError(err, failure);
                this.saving.set(false);
                this.agentSaveErrorTick.update((n) => n + 1);
                return of<AgentSaveResult>({ saved: false, error });
            }),
            shareReplay(1)
        );
        outcome.subscribe();
        return outcome;
    }

    updateSurface(id: number, patch: PartialUpdateSurfaceRequest): void {
        // Coalesce rapid edits of the same surface (e.g. deleting several collections in a
        // row) into one debounced PATCH. Sending them concurrently made the backend's
        // full-replace of surface knowledge race itself into a duplicate-key 500.
        const merged = { ...(this.pendingSurfacePatch.get(id) ?? {}), ...patch };
        this.pendingSurfacePatch.set(id, merged);
        this.saving.set(true);
        this.surfacePatch$.next(id);
    }

    private bumpSurfaceVersion(id: number): number {
        const next = (this.surfaceVersion.get(id) ?? 0) + 1;
        this.surfaceVersion.set(id, next);
        return next;
    }

    private flushSurfacePatch(id: number): void {
        const patch = this.pendingSurfacePatch.get(id);
        if (!patch) return;
        this.pendingSurfacePatch.delete(id);
        const context = fileAccessSaveContext(patch);
        this.surfacesApi.partialUpdate(id, patch, context).subscribe({
            next: (updated) => {
                this.bumpSurfaceVersion(id);
                this.surfaces.update((list) => list.map((s) => (s.id === id ? updated : s)));
                this.saving.set(false);
            },
            error: (err) => {
                this.saving.set(false);
                const fileAccessRefusal = touchesFileAccess(context) ? fileAccessRefusalMessage(err) : null;
                if (!fileAccessRefusal && !wasHandledByForbiddenInterceptor(err, context)) {
                    this.toast.error(this.extractError(err, 'Failed to save surface'));
                }
                // Revert the card's optimistic fields immediately (the store isn't optimistic,
                // so this needs no round-trip); the getById below just reconciles with server.
                this.surfaceSaveError.set({ surfaceId: id, tick: ++this.surfaceErrorTick, fileAccessRefusal });
                this.resyncSurface(id);
            },
        });
    }

    private resyncSurface(id: number): void {
        // A rejected save usually means our catalog of pickable tools/collections/files is
        // stale (an item was deleted elsewhere), so refresh those dropdown sources too.
        this.catalogs.reloadLoadedCatalogs();
        const version = this.bumpSurfaceVersion(id);
        this.surfacesApi
            .getById(id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (fresh) => {
                    // Drop this response if a newer save/resync superseded it while in flight.
                    if (this.surfaceVersion.get(id) !== version) return;
                    this.surfaces.update((list) => list.map((s) => (s.id === id ? fresh : s)));
                },
            });
    }

    duplicateAgent(id: number): void {
        const src = this.agents().find((a) => a.id === id);
        if (!src) return;
        this.saving.set(true);
        this.agentsApi
            .copy(src.id)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (created) => {
                    this.agents.update((list) => [...list, created]);
                    // The server clones the owned surfaces too. Reload always: our list may miss surfaces
                    // the source gained elsewhere, so it cannot tell whether there is anything to show.
                    this.reloadSurfaces();
                    this.selectAgent(created.id);
                    this.saving.set(false);
                    this.toast.success('Agent duplicated');
                    showCopyWarnings(this.toast, created.warnings);
                },
                error: (err) => {
                    this.saving.set(false);
                    if (wasHandledByForbiddenInterceptor(err)) return;
                    this.toast.error(this.extractError(err, 'Failed to duplicate agent'));
                },
            });
    }

    /** "Delete selected": the agents go to the recycle bin together, with one toast; the selection clears. */
    deleteAgents(ids: number[]): void {
        this.deleteMany(
            ids,
            (id) => this.agentsApi.delete(id),
            'agent',
            'agents',
            (deleted) => this.dropAgents(deleted)
        );
    }

    /** Takes deleted agents, and the surfaces they owned, out of the lists, the selections and the detail pane. */
    private dropAgents(ids: number[]): void {
        const gone = new Set(ids);
        this.agents.update((list) => list.filter((a) => !gone.has(a.id)));
        this.surfaces.update((list) => list.filter((s) => s.owner_agent == null || !gone.has(s.owner_agent)));
        const sel = this.selectedNode();
        if ((sel.kind === 'agent' || sel.kind === 'agent-doc') && gone.has(sel.id)) this.clearSelection();
        this.agentMultiSelection.remove(ids.map((id) => `agent:${id}`));
        this.selectedAgentIds.update((ticked) => new Set([...ticked].filter((id) => !gone.has(id))));
    }

    /** "Delete selected": the shared surfaces go to the recycle bin together, with one toast; the selection clears. */
    deleteSurfaces(ids: number[]): void {
        this.deleteMany(
            ids,
            (id) => this.surfacesApi.delete(id),
            'surface',
            'surfaces',
            (deleted) => this.dropSurfaces(deleted)
        );
    }

    /** Takes deleted surfaces out of the lists, the agents that used them, the selection and the detail pane. */
    private dropSurfaces(ids: number[]): void {
        const gone = new Set(ids);
        this.surfaces.update((list) => list.filter((s) => !gone.has(s.id)));
        this.agents.update((list) =>
            list.map((a) =>
                a.default_surfaces.some((ds) => gone.has(ds.surface))
                    ? { ...a, default_surfaces: a.default_surfaces.filter((ds) => !gone.has(ds.surface)) }
                    : a
            )
        );
        const sel = this.selectedNode();
        if (sel.kind === 'surface' && gone.has(sel.id)) this.clearSelection();
        this.surfaceMultiSelection.remove(ids.map((id) => `surface:${id}`));
    }

    private deleteMany(
        ids: number[],
        remove: (id: number) => Observable<unknown>,
        singular: string,
        plural: string,
        applyDeleted: (deleted: number[]) => void
    ): void {
        if (ids.length === 0) return;
        this.saving.set(true);
        forkJoin(
            ids.map((id) =>
                remove(id).pipe(
                    map(() => id),
                    catchError(() => of(null))
                )
            )
        ).subscribe((results) => {
            const deleted = results.filter((id): id is number => id !== null);
            applyDeleted(deleted);
            this.saving.set(false);
            if (deleted.length > 0) this.toast.success(movedToRecycleBinMessage(deleted.length, singular, plural));
            const failed = ids.length - deleted.length;
            if (failed > 0) this.toast.error(`Failed to delete ${failed} ${failed === 1 ? singular : plural}.`);
        });
    }

    deleteAgent(id: number): void {
        this.saving.set(true);
        this.agentsApi.delete(id).subscribe({
            next: () => {
                this.dropAgents([id]);
                this.saving.set(false);
                this.toast.success(movedToRecycleBinMessage(1, 'agent', 'agents'));
            },
            error: (err) => {
                this.saving.set(false);
                this.toast.error(this.extractError(err, 'Failed to delete agent'));
            },
        });
    }

    startAgentExport(): void {
        this.selectedAgentIds.set(new Set());
        this.agentExportMode.set(true);
    }

    cancelAgentExport(): void {
        this.agentExportMode.set(false);
        this.selectedAgentIds.set(new Set());
    }

    toggleAgentSelection(id: number): void {
        this.selectedAgentIds.update((ids) => {
            const next = new Set(ids);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
        });
    }

    toggleSelectAllAgents(): void {
        this.selectedAgentIds.set(this.allAgentsSelected() ? new Set() : new Set(this.agents().map((a) => a.id)));
    }

    /** Leaves export mode once the server has accepted the job; a refused start keeps the ticks to try again. */
    confirmAgentExport(): void {
        const existing = new Set(this.agents().map((a) => a.id));
        const ids = [...this.selectedAgentIds()].filter((id) => existing.has(id));
        if (ids.length === 0) {
            this.toast.info('Select at least one agent to export.');
            return;
        }
        this.exportAgents(ids, () => this.cancelAgentExport());
    }

    exportAgent(id: number): void {
        if (!this.agents().some((a) => a.id === id)) return;
        this.exportAgents([id]);
    }

    importAgents(): void {
        this.importWithReview
            .pickAndImport({
                entityLabel: 'agent',
                entityLabelPlural: 'agents',
                inspect: (file) => this.agentsApi.inspectImport(file),
                importFile: (file) => this.agentsApi.importAgents(file),
                importArchive: (file) =>
                    this.transferJobs
                        .startImport('agentDefinitions', file)
                        .pipe(switchMap((started) => this.transferJobs.waitForImport(started))),
                accept: '.json,.zip',
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => {
                this.toast.success('Agents imported successfully.');
                this.load();
                this.catalogs.reloadLoadedCatalogs();
            });
    }

    deleteSurface(id: number): void {
        this.saving.set(true);
        this.surfacesApi.delete(id).subscribe({
            next: () => {
                this.dropSurfaces([id]);
                this.saving.set(false);
                this.toast.success(movedToRecycleBinMessage(1, 'surface', 'surfaces'));
            },
            error: (err) => {
                this.saving.set(false);
                this.toast.error(this.extractError(err, 'Failed to delete surface'));
            },
        });
    }

    /** The first reason a failed save gives for `instruction_list` (the list or one of its items), else null. */
    private extractInstructionListError(err: unknown): string | null {
        const fieldError = extractApiErrors(err).find(
            ({ attr }) => attr === INSTRUCTION_LIST_FIELD || attr?.startsWith(`${INSTRUCTION_LIST_FIELD}.`)
        );
        return fieldError?.detail ?? null;
    }

    /**
     * Asks for the export options, then exports the agents as a background job, which outlives this page; nothing
     * runs when the user cancels. TransferExportService downloads the archive, warns about the dependencies left out
     * and reports a failure; an agent that is gone (404) also reloads the list.
     */
    private exportAgents(ids: number[], onStarted?: () => void): void {
        this.exportOptionsDialog
            .ask(ids.length, { singular: 'agent', plural: 'agents' })
            .pipe(
                switchMap(({ includeKnowledge }) =>
                    this.transferExport.export(this.startAgentExportJob(ids, includeKnowledge, onStarted))
                )
            )
            .subscribe();
    }

    private startAgentExportJob(
        ids: number[],
        includeKnowledge: boolean,
        onStarted?: () => void
    ): Observable<StartedTransferJob> {
        return this.transferJobs.startExport('agentDefinitions', { ids, include_knowledge: includeKnowledge }).pipe(
            tap({
                next: () => onStarted?.(),
                error: (error: unknown) => {
                    if (error instanceof HttpErrorResponse && error.status === 404) {
                        this.load();
                    }
                },
            })
        );
    }

    private extractError(err: unknown, fallback: string): string {
        return extractServerMessage(err) ?? fallback;
    }
}

/** The 403 a surface save of file rows or tools may get over file actions; the card shows it above its file list. */
const INLINE_FILE_ACCESS_CODES: ReadonlySet<string> = new Set(['entity_permission_denied']);

/**
 * A save of file rows or tools is checked against the saver's file actions: the card tells that refusal above its
 * file list, so the interceptor skips it. Any other 403 keeps the interceptor's toast and permission refresh.
 */
function fileAccessSaveContext(body: PartialUpdateSurfaceRequest): HttpContext {
    const touches = body.storage_items !== undefined || body.python_tools !== undefined;
    return new HttpContext().set(INLINE_FORBIDDEN_CODES, touches ? INLINE_FILE_ACCESS_CODES : new Set());
}

function touchesFileAccess(context: HttpContext): boolean {
    return context.get(INLINE_FORBIDDEN_CODES).size > 0;
}

/** The rows a copy of the surface takes: rows of files the copier can't see stay behind. */
function copyableStorageItems(surface: Surface): SurfaceStorageItem[] {
    return surface.storage_items.filter((item) => item.storage_file !== null);
}
