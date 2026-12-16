import { CdkDragDrop, DragDropModule } from '@angular/cdk/drag-drop';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    effect,
    inject,
    input,
    output,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    HelpTooltipComponent,
    SelectDropdownComponent,
    SelectDropdownListItem,
    SelectDropdownTriggerDirective,
} from '@shared/components';
import {
    CollapseOnOverflowDirective,
    EnterBlurDirective,
    HasPermissionDirective,
    TooltipWhenCollapsedDirective,
} from '@shared/directives';
import { ActionCode, LabelDto, ResourceCode } from '@shared/models';
import { computeUniqueName } from '@shared/utils';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../../services/config';
import { AgentDefaultSurface, AgentSurfacePlace } from '../../../../../models/agent-definition.model';
import {
    CreateSurfaceRequest,
    PartialUpdateSurfaceRequest,
    Surface,
    SurfaceSaveError,
} from '../../../../../models/surface.model';
import { getFirstAvailableSurfaceTab, SurfaceTabId } from '../../../../../models/surface-card.model';
import {
    categoryToPlace,
    placeToCategory,
    SURFACE_CATEGORIES,
    SurfaceCategoryConfig,
    SurfaceCategoryId,
} from '../../../../../models/surface-category.model';
import { SurfaceDragService } from '../../../../../services/surface-drag.service';
import { SurfaceCardComponent } from './surface-card/surface-card.component';

@Component({
    selector: 'app-agent-surfaces-panel',
    imports: [
        FormsModule,
        MatTooltip,
        EnterBlurDirective,
        AppSvgIconComponent,
        SurfaceCardComponent,
        DragDropModule,
        SelectDropdownComponent,
        SelectDropdownTriggerDirective,
        CollapseOnOverflowDirective,
        TooltipWhenCollapsedDirective,
        HelpTooltipComponent,
        HasPermissionDirective,
    ],
    templateUrl: './agent-surfaces-panel.component.html',
    styleUrls: ['./agent-surfaces-panel.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AgentSurfacesPanelComponent {
    private readonly surfaceDrag = inject(SurfaceDragService);
    private readonly permissionService = inject(PermissionsService);
    private readonly isRealtimeEnabled = inject(ConfigService).isRealtimeEnabled;

    readonly canCreateSurfaces = computed(() => this.permissionService.can(ResourceCode.Surfaces, ActionCode.Create));
    readonly canEditSurfaces = computed(() => this.permissionService.can(ResourceCode.Surfaces, ActionCode.Update));

    surfaces = input<Surface[]>([]);
    agentId = input<number | null>(null);
    /** The user may not edit this agent: its surfaces, places and attachments are its content (Edit on the agent). */
    readOnly = input<boolean>(false);
    /** The owning AgentDefinition's llm_config — forwarded to each surface card's
     * RAG panel so suggested-params requests know which LLM's context window to use. */
    llmConfigId = input<number | null>(null);
    defaultSurfaces = input<AgentDefaultSurface[]>([]);
    sharedSurfaceIds = input<ReadonlySet<number>>(new Set<number>());
    /** The groups in explorer order; "Add from shared" lists the shared surfaces under them. */
    groups = input<LabelDto[]>([]);
    saving = input<boolean>(false);
    /** Last surface-save failure from the store; forwarded to each card for per-id revert. */
    saveError = input<SurfaceSaveError | null>(null);
    /** Bumped by the store when a surface CREATE fails, so the draft is kept for retry. */
    surfaceCreateErrorTick = input<number>(0);

    readonly createSurface = output<{ body: CreateSurfaceRequest; place: SurfaceCategoryId }>();
    readonly setSharedInCategory = output<{ surfaceIds: number[]; category: SurfaceCategoryId }>();
    readonly dropSharedSurface = output<{ surfaceId: number; category: SurfaceCategoryId }>();
    readonly setSurfacePlaces = output<{ surfaceId: number; places: AgentSurfacePlace[] }>();
    readonly makeSharedSurface = output<number>();
    readonly detachSurface = output<number>();
    readonly deleteSurface = output<number>();
    readonly duplicateSurface = output<number>();
    readonly makeAgentSpecificCopy = output<number>();
    readonly openSource = output<number>();
    readonly openUsage = output<number>();
    readonly renameSurface = output<{ id: number; name: string }>();
    readonly surfaceChange = output<{ id: number; patch: PartialUpdateSurfaceRequest }>();
    readonly viewSummary = output<{ place: SurfaceCategoryId; surfaceIds: number[] }>();

    /**
     * Without voice there is no Realtime category. Its stored places stay: every place change starts from the agent's
     * full place list, not from the categories shown here.
     */
    readonly categories = SURFACE_CATEGORIES.filter((category) => this.isRealtimeEnabled || category.id !== 'realtime');
    readonly searchQuery = signal('');
    readonly expandedSurfaceId = signal<number | null>(null);
    private readonly activeTabBySurfaceId = signal<ReadonlyMap<number, SurfaceTabId>>(new Map());
    readonly dragging = signal<boolean>(false);
    readonly draftCategoryId = signal<SurfaceCategoryId | null>(null);
    readonly draftName = signal<string>('');
    // Guards against a burst of draft-content changes POSTing the surface more than once.
    private draftMaterializing = false;
    private lastCreateErrorTick = 0;

    private readonly knownSurfaceIdsBeforeCreate = signal<Set<number> | null>(null);

    constructor() {
        // Success: a newly-created surface appeared → swap the draft for it (drop the draft,
        // open the real one).
        effect(() => {
            const known = this.knownSurfaceIdsBeforeCreate();
            if (!known) return;
            const created = this.surfaces().find((s) => !known.has(s.id));
            if (!created) return;
            this.knownSurfaceIdsBeforeCreate.set(null);
            this.draftMaterializing = false;
            const draftTab = this.draftSurfaceCard()?.activeTab();
            this.cancelDraft();
            this.expandedSurfaceId.set(created.id);
            if (draftTab) this.onCardActiveTabChange(created, draftTab);
        });

        // Error: a create failed → keep the draft mounted and re-enable retry.
        effect(() => {
            const tick = this.surfaceCreateErrorTick();
            untracked(() => {
                if (tick === this.lastCreateErrorTick) return;
                this.lastCreateErrorTick = tick;
                this.draftMaterializing = false;
                this.knownSurfaceIdsBeforeCreate.set(null);
            });
        });
    }

    private readonly surfaceById = computed<Map<number, Surface>>(() => new Map(this.surfaces().map((s) => [s.id, s])));

    readonly surfacesByCategory = computed<Map<SurfaceCategoryId, Surface[]>>(() => {
        const q = this.searchQuery().trim().toLowerCase();
        const byId = this.surfaceById();
        const result = new Map<SurfaceCategoryId, Surface[]>(this.categories.map((c) => [c.id, []]));
        const seenByCategory = new Map<SurfaceCategoryId, Set<number>>(
            this.categories.map((c) => [c.id, new Set<number>()])
        );

        for (const ds of this.defaultSurfaces()) {
            const categoryId = placeToCategory(ds.place);
            const seen = seenByCategory.get(categoryId);
            if (!seen || seen.has(ds.surface)) continue;

            const surface = byId.get(ds.surface);
            if (!surface) continue;
            if (q && !surface.name.toLowerCase().includes(q)) continue;

            seen.add(ds.surface);
            result.get(categoryId)!.push(surface);
        }

        return result;
    });

    // ---- shared surface drop from the sidebar tree ----
    readonly sharedDropCategoryId = signal<SurfaceCategoryId | null>(null);

    onSharedDragOver(event: DragEvent, category: SurfaceCategoryId): void {
        if (this.readOnly() || !this.surfaceDrag.isDragging()) return;
        event.preventDefault();
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
        this.sharedDropCategoryId.set(category);
    }

    onSharedDragLeave(event: DragEvent, category: SurfaceCategoryId): void {
        const host = event.currentTarget as HTMLElement;
        const related = event.relatedTarget as Node | null;
        if (related && host.contains(related)) return;
        if (this.sharedDropCategoryId() === category) this.sharedDropCategoryId.set(null);
    }

    onSharedDrop(event: DragEvent, category: SurfaceCategoryId): void {
        this.sharedDropCategoryId.set(null);
        const dragged = this.surfaceDrag.dragged();
        if (!dragged) return;
        event.preventDefault();
        this.surfaceDrag.end();
        this.dropSharedSurface.emit({ surfaceId: dragged.id, category });
    }

    placesForSurface(surfaceId: number): AgentSurfacePlace[] {
        return this.defaultSurfaces()
            .filter((ds) => ds.surface === surfaceId)
            .map((ds) => ds.place);
    }

    // Move-instance DnD with invariant guardrails: dropping into Every-Place collapses to
    // ['all']; dragging out of Every-Place replaces 'all' with the target concrete; otherwise
    // the source place is removed and the target added.
    onSurfaceDropped(event: CdkDragDrop<SurfaceCategoryId>, target: SurfaceCategoryId): void {
        const surface = event.item.data as Surface;
        if (event.previousContainer === event.container) return;
        const from = event.previousContainer.data;
        let next: AgentSurfacePlace[];
        if (target === 'every-place') {
            next = ['all'];
        } else if (from === 'every-place') {
            next = [categoryToPlace(target)];
        } else {
            const fromPlace = categoryToPlace(from);
            const targetPlace = categoryToPlace(target);
            const kept = this.placesForSurface(surface.id).filter((p) => p !== fromPlace && p !== 'all');
            next = kept.includes(targetPlace) ? kept : [...kept, targetPlace];
        }
        this.setSurfacePlaces.emit({ surfaceId: surface.id, places: next });
    }

    onViewSummary(category: SurfaceCategoryId): void {
        const own = (this.surfacesByCategory().get(category) ?? []).map((s) => s.id);
        const everyPlace = (this.surfacesByCategory().get('every-place') ?? []).map((s) => s.id);
        const surfaceIds = [...new Set([...everyPlace, ...own])];
        if (surfaceIds.length) this.viewSummary.emit({ place: category, surfaceIds });
    }

    private readonly summaryAvailableByCategory = computed<Map<SurfaceCategoryId, boolean>>(() => {
        const rows = this.defaultSurfaces();
        const hasEveryPlace = rows.some((ds) => ds.place === 'all');
        const map = new Map<SurfaceCategoryId, boolean>();
        for (const category of this.categories) {
            if (category.id === 'every-place') {
                map.set(category.id, false);
                continue;
            }
            const targetPlace = categoryToPlace(category.id);
            const own = new Set(rows.filter((ds) => ds.place === targetPlace).map((ds) => ds.surface));
            map.set(category.id, hasEveryPlace || own.size >= 2);
        }
        return map;
    });

    canViewSummary(category: SurfaceCategoryId): boolean {
        const canViewTools = this.permissionService.can(ResourceCode.Tools, ActionCode.Read);
        const canViewFiles = this.permissionService.can(ResourceCode.Files, ActionCode.Read);
        const canViewKnowledges = this.permissionService.can(ResourceCode.KnowledgeSources, ActionCode.Read);
        if (!canViewTools && !canViewFiles && !canViewKnowledges) return false;

        return this.summaryAvailableByCategory().get(category) ?? false;
    }

    isShared(surface: Surface): boolean {
        return this.sharedSurfaceIds().has(surface.id);
    }

    /**
     * Shared surfaces under their group's title, groups in explorer order and the ungrouped last under
     * "No group". No titles at all while none of them is in a group.
     */
    private readonly sharedItems = computed<SelectDropdownListItem<number>[]>(() => {
        const shared = this.sharedSurfaceIds();
        const sharedSurfaces = this.surfaces().filter((s) => shared.has(s.id));
        const groups = this.groups();
        // A group missing from the list (just deleted) counts as no group, as in the explorer.
        const rankByGroupId = new Map(groups.map((group, index) => [group.id, index]));
        const rankOf = (surface: Surface): number =>
            (surface.group == null ? undefined : rankByGroupId.get(surface.group)) ?? groups.length;
        if (sharedSurfaces.every((s) => rankOf(s) === groups.length)) {
            return sharedSurfaces.map((s) => ({ name: s.name, value: s.id }));
        }
        return [...sharedSurfaces]
            .sort((a, b) => rankOf(a) - rankOf(b))
            .map((s) => ({ name: s.name, value: s.id, group: groups[rankOf(s)]?.name ?? 'No group' }));
    });

    private readonly attachedSharedByCategory = computed<Map<SurfaceCategoryId, number[]>>(() => {
        const shared = this.sharedSurfaceIds();
        const map = new Map<SurfaceCategoryId, number[]>();
        for (const category of this.categories) {
            const targetPlace = categoryToPlace(category.id);
            map.set(
                category.id,
                this.defaultSurfaces()
                    .filter((ds) => shared.has(ds.surface) && ds.place === targetPlace)
                    .map((ds) => ds.surface)
            );
        }
        return map;
    });

    private readonly tipResolvers = new Map<SurfaceCategoryId, (value: unknown) => string | null>();

    sharedItemsFor(): SelectDropdownListItem<number>[] {
        return this.sharedItems();
    }

    attachedSharedFor(category: SurfaceCategoryId): number[] {
        return this.attachedSharedByCategory().get(category) ?? [];
    }

    sharedTipFor(category: SurfaceCategoryId): (value: unknown) => string | null {
        const cached = this.tipResolvers.get(category);
        if (cached) return cached;
        const resolver = (value: unknown): string | null => {
            if (typeof value !== 'number' || category === 'every-place') return null;
            const places = this.placesForSurface(value);
            if (!places.includes('all')) return null;
            const label = this.categories.find((c) => c.id === category)?.label ?? '';
            return `Place in Only ${label}`;
        };
        this.tipResolvers.set(category, resolver);
        return resolver;
    }

    onAddFromShared(values: unknown[], category: SurfaceCategoryId): void {
        const surfaceIds = values.filter((v): v is number => typeof v === 'number');
        this.setSharedInCategory.emit({ surfaceIds, category });
    }

    onDragStarted(): void {
        window.getSelection()?.removeAllRanges();
        this.dragging.set(true);
    }

    isExpanded(surface: Surface): boolean {
        return this.expandedSurfaceId() === surface.id;
    }

    onCardExpanded(surface: Surface, expanded: boolean): void {
        this.knownSurfaceIdsBeforeCreate.set(null);
        this.draftCategoryId.set(null);
        this.expandedSurfaceId.set(expanded ? surface.id : null);
    }

    activeTabFor(surface: Surface): SurfaceTabId | null {
        const stored = this.activeTabBySurfaceId().get(surface.id);
        if (stored) return stored;
        return getFirstAvailableSurfaceTab((resource) => this.permissionService.can(resource, ActionCode.Read));
    }

    onCardActiveTabChange(surface: Surface, tab: SurfaceTabId | null): void {
        if (!tab) return;
        this.activeTabBySurfaceId.update((map) => new Map(map).set(surface.id, tab));
    }

    private readonly draftSurfaceCard = viewChild('draftSurfaceCard', { read: SurfaceCardComponent });

    readonly anyDragActive = computed<boolean>(() => this.dragging() || this.surfaceDrag.isDragging());

    isDrafting(categoryId: SurfaceCategoryId): boolean {
        return this.draftCategoryId() === categoryId;
    }

    startCreateSurface(categoryId: SurfaceCategoryId): void {
        this.knownSurfaceIdsBeforeCreate.set(null);
        this.expandedSurfaceId.set(null);
        this.draftName.set('');
        this.draftMaterializing = false;
        this.draftCategoryId.set(categoryId);
    }

    cancelDraft(): void {
        this.draftCategoryId.set(null);
        this.draftName.set('');
    }

    saveDraft(): void {
        const name = this.draftName().trim();
        if (!name) return;
        this.materializeDraft(name);
    }

    onDraftContentChanged(): void {
        const name = this.draftName().trim() || this.defaultSurfaceName();
        this.materializeDraft(name);
    }

    private materializeDraft(name: string): void {
        if (this.draftMaterializing) return;
        const place = this.draftCategoryId();
        const card = this.draftSurfaceCard();
        if (!place || !card) return;
        if (card.refuseIfKnowledgeInvalid() || card.refuseIfConnectionsIncomplete()) return;
        this.draftMaterializing = true;
        this.knownSurfaceIdsBeforeCreate.set(new Set(this.surfaces().map((s) => s.id)));
        this.createSurface.emit({ body: card.buildCreateRequest(name), place });
    }

    private defaultSurfaceName(): string {
        return computeUniqueName(
            'Untitled Surface',
            this.surfaces().map((s) => s.name)
        );
    }

    categoryTrackBy(_index: number, category: SurfaceCategoryConfig): SurfaceCategoryId {
        return category.id;
    }

    surfaceTrackBy(_index: number, surface: Surface): number {
        return surface.id;
    }

    protected readonly ResourceCode = ResourceCode;
    protected readonly ActionCode = ActionCode;
}
