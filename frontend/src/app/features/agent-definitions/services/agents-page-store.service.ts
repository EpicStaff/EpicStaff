import { HttpContext, HttpErrorResponse } from '@angular/common/http';
import { computed, DestroyRef, inject, Injectable, ResourceRef, signal } from '@angular/core';
import { rxResource, takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActionCode, LabelDto, ResourceCode } from '@shared/models';
import { ExportOptionsDialogService } from '@shared/services';
import {
    computeUniqueCopyName,
    computeUniqueName,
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
import { ProfileService } from '../../../services/auth/profile.service';
import { ToastService } from '../../../services/notifications';
import { ImportWithReviewService } from '../../flows/components/import-review-dialog/import-with-review.service';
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
    GroupAssignTarget,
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
import { BranchTreeNode, ExplorerGroupBlock, groupBlockKey, GroupedSectionId } from '../models/tree-node.model';
import { AgentDefinitionsApiService } from './agent-definitions-api.service';
import { AgentGroupsStorageService } from './agent-groups-storage.service';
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

const VISIBLE_SECTIONS_STORAGE_KEY = 'agents-explorer/visibleSections';

const SURFACE_PATCH_DEBOUNCE_MS = 400;

/** Collapsed group blocks, per user: `<prefix>/<user id>` holds an array of `groupBlockKey`s. */
const COLLAPSED_GROUPS_STORAGE_PREFIX = 'agents-explorer/collapsedGroups';

/** The inline "new group" input in the Agents section; `assign` is moved into the group once it exists. */
export interface NewGroupDraft {
    assign: GroupAssignTarget | null;
}

function collapsedGroupsStorageKey(userId: number | undefined): string | null {
    return userId === undefined ? null : `${COLLAPSED_GROUPS_STORAGE_PREFIX}/${userId}`;
}

function loadCollapsedGroups(storageKey: string | null): ReadonlySet<string> {
    if (storageKey === null) return new Set();
    try {
        const parsed: unknown = JSON.parse(localStorage.getItem(storageKey) ?? '[]');
        return new Set(Array.isArray(parsed) ? parsed.filter((key): key is string => typeof key === 'string') : []);
    } catch {
        return new Set();
    }
}

function isNode(node: BranchTreeNode | null): node is BranchTreeNode {
    return node !== null;
}

function loadVisibleSections(): Set<ExplorerSectionId> {
    const permissionService = inject(PermissionsService);

    const permittedSections = EXPLORER_SECTIONS.filter((s) =>
        permissionService.can(s.resourceCode, ActionCode.Read)
    ).map((s) => s.id);

    try {
        const raw = localStorage.getItem(VISIBLE_SECTIONS_STORAGE_KEY);
        if (!raw) return new Set(permittedSections);
        const parsed = JSON.parse(raw) as ExplorerSectionId[];
        const valid = parsed.filter((id) => permittedSections.includes(id));
        const set = new Set(valid);
        set.add('agents');
        return set;
    } catch {
        return new Set(permittedSections);
    }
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
    private readonly groupsStore = inject(AgentGroupsStorageService);
    private readonly collapsedGroupsKey = collapsedGroupsStorageKey(inject(ProfileService).currentUserSignal()?.id);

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

    readonly expandedSections = signal<Set<ExplorerSectionId>>(new Set(['agents']));

    readonly visibleSections = signal<Set<ExplorerSectionId>>(loadVisibleSections());

    readonly storageActivated = signal<boolean>(false);
    readonly agentExportMode = signal<boolean>(false);
    readonly selectedAgentIds = signal<Set<number>>(new Set());
    readonly selectedAgentCount = computed<number>(() => this.selectedAgentIds().size);
    readonly allAgentsSelected = computed<boolean>(() => {
        const agents = this.agents();
        const selected = this.selectedAgentIds();
        return agents.length > 0 && agents.every((a) => selected.has(a.id));
    });

    /** The org's groups, sorted by name. */
    readonly groups = computed<LabelDto[]>(() =>
        [...this.groupsStore.labels()].sort((a, b) => a.name.localeCompare(b.name))
    );

    readonly groupsById = computed<ReadonlyMap<number, LabelDto>>(
        () => new Map(this.groups().map((group) => [group.id, group]))
    );

    /** `groupBlockKey`s of the collapsed group blocks, kept per user in localStorage. */
    readonly collapsedGroups = signal<ReadonlySet<string>>(loadCollapsedGroups(this.collapsedGroupsKey));

    /** The group whose header shows the inline rename input. */
    readonly renamingGroupId = signal<number | null>(null);

    /** Set while the inline "new group" input is shown. */
    readonly newGroupDraft = signal<NewGroupDraft | null>(null);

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
        if (id === 'storage' && this.expandedSections().has('storage')) {
            this.storageActivated.set(true);
        }
    }

    activateStorage(): void {
        this.storageActivated.set(true);
    }

    setVisibleSections(ids: Set<ExplorerSectionId>): void {
        const next = new Set(ids);
        next.add('agents');
        this.visibleSections.set(next);
        this.persistVisibleSections();
    }

    private persistVisibleSections(): void {
        try {
            localStorage.setItem(VISIBLE_SECTIONS_STORAGE_KEY, JSON.stringify([...this.visibleSections()]));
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

    readonly isStorageSelected = computed<boolean>(() => this.selectedNode().kind === 'storage');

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
        this.visibleSections.update((set) => {
            if (set.has('surfaces')) return set;
            const next = new Set(set);
            next.add('surfaces');
            return next;
        });
        this.persistVisibleSections();
        this.expandedSections.update((set) => {
            if (set.has('surfaces')) return set;
            const next = new Set(set);
            next.add('surfaces');
            return next;
        });
        this.selectSurface(id);
    }

    selectStorage(path: string): void {
        this.selectedNode.set({ kind: 'storage', path });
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

    /** The flat agent list, used while the org has no groups. */
    readonly agentsTree = computed<BranchTreeNode[]>(() => {
        const query = this.searchQuery();
        return this.agents()
            .map((agent) => this.agentNode(agent, query))
            .filter(isNode);
    });

    /** The flat shared-surface list, used while the org has no groups. */
    readonly surfacesTree = computed<BranchTreeNode[]>(() => {
        const query = this.searchQuery();
        return this.sharedSurfaces()
            .map((surface) => this.sharedSurfaceNode(surface, query))
            .filter(isNode);
    });

    /**
     * The Agents section as group blocks, or null while the org has no groups (render `agentsTree`).
     * Every group is listed, empty ones too, so they can be dropped onto.
     */
    readonly agentGroupBlocks = computed<ExplorerGroupBlock[] | null>(() =>
        this.groupBlocks(this.agents(), (agent, query) => this.agentNode(agent, query), true)
    );

    /**
     * The Shared Surfaces section as group blocks, or null while the org has no groups (render
     * `surfacesTree`). Only groups holding a shared surface are listed; owned surfaces are never grouped.
     */
    readonly surfaceGroupBlocks = computed<ExplorerGroupBlock[] | null>(() =>
        this.groupBlocks(this.sharedSurfaces(), (surface, query) => this.sharedSurfaceNode(surface, query), false)
    );

    /**
     * Buckets items by group: groups sorted by name, then the ungrouped items, which sit beside the
     * groups with no header of their own. An item whose group is unknown (deleted meanwhile) counts as
     * ungrouped, so it shows exactly once. While searching, a group whose name matches shows all its
     * members; otherwise only matching members are shown and a group with none is left out. The
     * ungrouped block is always last and is listed even when empty unless searching: the section hides
     * it while empty except as a drop target.
     */
    private groupBlocks<T extends { group: number | null }>(
        items: T[],
        toNode: (item: T, query: string) => BranchTreeNode | null,
        keepEmptyGroups: boolean
    ): ExplorerGroupBlock[] | null {
        const groups = this.groups();
        if (groups.length === 0) return null;
        const query = this.searchQuery();
        const known = this.groupsById();
        const membersByGroup = new Map<number | null, T[]>();
        for (const item of items) {
            const groupId = item.group != null && known.has(item.group) ? item.group : null;
            const members = membersByGroup.get(groupId) ?? [];
            members.push(item);
            membersByGroup.set(groupId, members);
        }

        const blocks: ExplorerGroupBlock[] = [];
        for (const group of groups) {
            const members = membersByGroup.get(group.id) ?? [];
            if (members.length === 0 && !keepEmptyGroups) continue;
            const groupMatches = query !== '' && group.name.toLowerCase().includes(query);
            const nodes = members.map((item) => toNode(item, groupMatches ? '' : query)).filter(isNode);
            if (query !== '' && !groupMatches && nodes.length === 0) continue;
            blocks.push({
                groupId: group.id,
                label: group.name,
                memberCount: members.length,
                nodes,
            });
        }

        const ungrouped = membersByGroup.get(null) ?? [];
        const ungroupedNodes = ungrouped.map((item) => toNode(item, query)).filter(isNode);
        if (query === '' || ungroupedNodes.length > 0) {
            blocks.push({
                groupId: null,
                label: 'Ungrouped',
                memberCount: ungrouped.length,
                nodes: ungroupedNodes,
            });
        }
        return blocks;
    }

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

        return { kind: 'agent', agentId: agent.id, label: agent.name, children, groupId: agent.group };
    }

    private sharedSurfaceNode(surface: Surface, query: string): BranchTreeNode | null {
        if (query && !surface.name.toLowerCase().includes(query)) return null;
        return { kind: 'surface', surfaceId: surface.id, label: surface.name, locked: false, groupId: surface.group };
    }

    // ---- groups ----

    /** Collapsed state of a group block; a search shows every block expanded. */
    isGroupCollapsed(section: GroupedSectionId, groupId: number | null): boolean {
        return this.searchQuery() === '' && this.collapsedGroups().has(groupBlockKey(section, groupId));
    }

    toggleGroupCollapsed(section: GroupedSectionId, groupId: number | null): void {
        const key = groupBlockKey(section, groupId);
        const next = new Set(this.collapsedGroups());
        if (next.has(key)) next.delete(key);
        else next.add(key);
        this.setCollapsedGroups(next);
    }

    /** Collapses or expands every group of the section; the ungrouped items have no header to collapse. */
    setAllGroupsCollapsed(section: GroupedSectionId, collapsed: boolean): void {
        const keys = this.groups().map((group) => groupBlockKey(section, group.id));
        const next = new Set(this.collapsedGroups());
        for (const key of keys) {
            if (collapsed) next.add(key);
            else next.delete(key);
        }
        this.setCollapsedGroups(next);
    }

    /** Opens the inline "new group" input at the top of the Agents section. */
    startNewGroup(assign: GroupAssignTarget | null = null): void {
        this.renamingGroupId.set(null);
        this.newGroupDraft.set({ assign });
        if (!this.isSectionExpanded('agents')) this.toggleSection('agents');
    }

    cancelNewGroup(): void {
        this.newGroupDraft.set(null);
    }

    /**
     * Creates a group (flat) and moves `assign` into it. Errors are left to the
     * caller, which shows them next to the name it asked for.
     */
    createGroup(name: string, assign: GroupAssignTarget | null): Observable<LabelDto> {
        return this.groupsStore.createLabel(name.trim(), null).pipe(
            tap((created) => {
                if (assign) this.moveToGroup(assign, created.id);
            })
        );
    }

    startRenameGroup(groupId: number): void {
        this.newGroupDraft.set(null);
        this.renamingGroupId.set(groupId);
    }

    cancelRenameGroup(): void {
        this.renamingGroupId.set(null);
    }

    renameGroup(groupId: number, name: string): void {
        this.renamingGroupId.set(null);
        const group = this.groupsById().get(groupId);
        const trimmed = name.trim();
        if (!group || !trimmed || trimmed === group.name) return;
        this.groupsStore.renameLabel(groupId, trimmed).subscribe({
            error: (err) => this.toast.error(this.extractError(err, 'Failed to rename group')),
        });
    }

    /** Deletes the group; the backend ungroups its members, so they are ungrouped here too. */
    deleteGroup(groupId: number): void {
        const name = this.groupsById().get(groupId)?.name ?? 'Group';
        this.groupsStore.deleteLabel(groupId).subscribe({
            next: () => {
                this.agents.update((list) => list.map((a) => (a.group === groupId ? { ...a, group: null } : a)));
                this.surfaces.update((list) => list.map((s) => (s.group === groupId ? { ...s, group: null } : s)));
                const next = new Set(this.collapsedGroups());
                next.delete(groupBlockKey('agents', groupId));
                next.delete(groupBlockKey('surfaces', groupId));
                this.setCollapsedGroups(next);
                if (this.renamingGroupId() === groupId) this.renamingGroupId.set(null);
                // A new agent being drafted into the deleted group would otherwise be created into a missing group.
                const selected = this.selectedNode();
                if (selected.kind === 'draft-agent' && selected.groupId === groupId) {
                    this.selectedNode.set({ ...selected, groupId: null });
                }
                this.toast.success(`Group "${name}" ungrouped`);
            },
            error: (err) => this.toast.error(this.extractError(err, 'Failed to ungroup')),
        });
    }

    moveToGroup(target: GroupAssignTarget, groupId: number | null): void {
        if (target.kind === 'agent') this.moveAgentToGroup(target.id, groupId);
        else this.moveSurfaceToGroup(target.id, groupId);
    }

    /**
     * The breadcrumb group crumb belongs to whoever owns the group of what is open: the agent itself, the
     * agent of an instruction or of a surface opened under it (those follow their agent), or a shared surface.
     */
    moveSelectionToGroup(groupId: number | null): void {
        const agent = this.selectedAgent() ?? this.selectedAgentDoc()?.agent ?? this.selectedSurfaceView()?.ownerAgent;
        if (agent) {
            this.moveAgentToGroup(agent.id, groupId);
            return;
        }
        const surface = this.selectedSurface();
        if (surface) this.moveSurfaceToGroup(surface.id, groupId);
    }

    moveAgentToGroup(agentId: number, groupId: number | null): void {
        const agent = this.agents().find((a) => a.id === agentId);
        if (!agent || agent.group === groupId) return;
        this.agentsApi.partialUpdate(agentId, { group: groupId }).subscribe({
            next: (updated) => this.replaceAgent(updated),
            error: (err) => this.toast.error(this.extractError(err, 'Failed to move agent to group')),
        });
    }

    /** Only shared surfaces have a group: the backend rejects one on an owned surface. */
    moveSurfaceToGroup(surfaceId: number, groupId: number | null): void {
        const surface = this.surfaces().find((s) => s.id === surfaceId);
        if (!surface || surface.owner_agent != null || surface.group === groupId) return;
        this.updateSurface(surfaceId, { group: groupId });
    }

    private setCollapsedGroups(next: ReadonlySet<string>): void {
        this.collapsedGroups.set(next);
        if (this.collapsedGroupsKey === null) return;
        try {
            localStorage.setItem(this.collapsedGroupsKey, JSON.stringify([...next]));
        } catch {}
    }

    load(): void {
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

        // Fetched fresh with the items so the tree is grouped on first paint; a failure leaves it ungrouped.
        const groups$ = this.groupsStore.loadLabels(true);

        forkJoin({ agents: agents$, surfaces: surfaces$, groups: groups$ }).subscribe(({ agents, surfaces }) => {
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

    beginCreateSurface(): void {
        this.selectedNode.set({ kind: 'draft-surface', id: null });
    }

    /** Opens the new-agent form; with `groupId` the agent is created in that group, whose block is expanded. */
    beginCreateAgent(groupId: number | null = null): void {
        if (groupId !== null && this.isGroupCollapsed('agents', groupId)) this.toggleGroupCollapsed('agents', groupId);
        this.agentCreatedFromDraftId.set(null);
        this.agentDraftSequence.update((sequence) => sequence + 1);
        this.selectedNode.set({ kind: 'draft-agent', id: null, groupId });
    }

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
                // A shared copy stays in the source's group; the backend rejects a group on an owned surface.
                group: src.owner_agent == null ? src.group : null,
                python_tools: src.python_tools,
                mcp_tools: src.mcp_tools,
                storage_items: storageItems,
                knowledge: src.knowledge,
            },
            'Surface duplicated',
            (created) => {
                this.reportHiddenFilesNotCopied(src.storage_items.length - storageItems.length);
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
                group: null,
                python_tools: src.python_tools,
                mcp_tools: src.mcp_tools,
                storage_items: storageItems,
                knowledge: src.knowledge,
            },
            'Agent-specific copy created',
            () => {
                this.reportHiddenFilesNotCopied(src.storage_items.length - storageItems.length);
                this.afterAgentSurfaceChange(agentId, () => this.selectAgentSurfaces(agentId));
            },
            src.id
        );
    }

    saveNewSurface(body: CreateSurfaceRequest): void {
        this.createSurface({ ...body, owner_agent: null }, 'Surface created', (created) =>
            this.selectSurface(created.id)
        );
    }

    createSurfaceForAgent(
        agentId: number,
        body: CreateSurfaceRequest,
        category: SurfaceCategoryId = 'every-place'
    ): void {
        this.createSurface({ ...body, owner_agent: agentId, group: null }, 'Surface created', (created) =>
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
                const fileAccessRefusal = touchesFileAccess(context) ? fileAccessRefusalMessage(err?.error) : null;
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
    private reportHiddenFilesNotCopied(count: number): void {
        if (count === 0) return;
        const files = count === 1 ? "1 file you can't see was" : `${count} files you can't see were`;
        this.toast.warning(`${files} not copied`);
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
        const group = draft.kind === 'draft-agent' ? (draft.groupId ?? null) : null;
        return this.runAgentSave(
            this.agentsApi.create({ ...body, name: trimmed, group }),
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
                const fileAccessRefusal = touchesFileAccess(context) ? fileAccessRefusalMessage(err?.error) : null;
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

    deleteAgent(id: number): void {
        this.saving.set(true);
        this.agentsApi.delete(id).subscribe({
            next: () => {
                this.agents.update((list) => list.filter((a) => a.id !== id));
                this.surfaces.update((list) => list.filter((s) => s.owner_agent !== id));
                const sel = this.selectedNode();
                if (sel.kind === 'agent' && sel.id === id) {
                    this.clearSelection();
                }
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
                this.surfaces.update((list) => list.filter((s) => s.id !== id));
                this.agents.update((list) =>
                    list.map((a) =>
                        a.default_surfaces.some((ds) => ds.surface === id)
                            ? { ...a, default_surfaces: a.default_surfaces.filter((ds) => ds.surface !== id) }
                            : a
                    )
                );
                const sel = this.selectedNode();
                if (sel.kind === 'surface' && sel.id === id) {
                    this.clearSelection();
                }
                this.saving.set(false);
                this.toast.success(movedToRecycleBinMessage(1, 'surface', 'surfaces'));
            },
            error: (err) => {
                this.saving.set(false);
                this.toast.error(this.extractError(err, 'Failed to delete surface'));
            },
        });
    }

    /** First message under `instruction_list` in a DRF error body (flat or nested per item), else null. */
    /** The API envelope flattens field errors into `message` as "<field>: <text>". */
    private extractInstructionListError(err: unknown): string | null {
        const message = (err as { error?: { message?: unknown } })?.error?.message;
        const prefix = 'instruction_list: ';
        return typeof message === 'string' && message.startsWith(prefix) ? message.slice(prefix.length) : null;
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
        const e = err as { error?: Record<string, unknown> };
        const body = e?.error;
        if (!body) return fallback;
        if (typeof body === 'string') return body;
        if (typeof body['detail'] === 'string') return body['detail'] as string;
        if (typeof body['message'] === 'string') return body['message'] as string;
        for (const v of Object.values(body)) {
            if (typeof v === 'string') return v;
            if (Array.isArray(v) && typeof v[0] === 'string') return v[0] as string;
        }
        return fallback;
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
