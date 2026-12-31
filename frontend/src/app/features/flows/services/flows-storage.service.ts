import { computed, inject, Injectable, signal } from '@angular/core';
import { BulkDeleteResponse, BulkDeleteTarget, FileAccessDroppedWarning } from '@shared/models';
import { StorageService } from '@shared/services';
import { Observable, of, throwError } from 'rxjs';
import { catchError, delay, shareReplay, tap } from 'rxjs/operators';

import { EMPTY_FLOWS_FILTER, FlowsFilterState } from '../models/flow-filter.model';
import {
    CreateGraphDtoRequest,
    GetGraphLightRequest,
    GraphDto,
    PatchGraphDtoRequest,
    UpdateGraphDtoRequest,
} from '../models/graph.model';
import { compareFlows, evaluateCustomFilter, evaluateFlowConditionGroups } from '../utils/flow-filter.utils';
import { FlowsApiService } from './flows-api.service';
import { LabelsStorageService } from './labels-storage.service';
import { WaitingSessionsGuardService } from './waiting-sessions-guard.service';

const TEMPLATE_FLOWS: GraphDto[] = [];

@Injectable({
    providedIn: 'root',
})
export class FlowsStorageService implements StorageService, BulkDeleteTarget {
    private readonly flowsApiService = inject(FlowsApiService);
    private readonly labelsStorage = inject(LabelsStorageService);
    private readonly waitingSessionsGuard = inject(WaitingSessionsGuardService);

    // --- State Signals ---
    private flowsSignal = signal<GetGraphLightRequest[]>([]);
    private flowsLoaded = signal<boolean>(false);
    private templatesSignal = signal<GraphDto[]>([]);
    private templatesLoaded = signal<boolean>(false);
    private filterSignal = signal<FlowsFilterState>(EMPTY_FLOWS_FILTER);

    // --- Public State Accessors ---
    public readonly isFlowsLoaded = this.flowsLoaded.asReadonly();
    public readonly isTemplatesLoaded = this.templatesLoaded.asReadonly();
    public readonly flows = this.flowsSignal.asReadonly();
    public readonly filter = this.filterSignal.asReadonly();

    public selectMode = signal<boolean>(false);
    public selectedFlowIds = signal<number[]>([]);
    /** True while a bulk delete triggered from select mode is in flight. Lives here, not on a
     *  page component, because `my-flows` (routed via `router-outlet`) and the flows list page
     *  both need it and have no direct parent-child binding to share it through. */
    public isDeleting = signal<boolean>(false);

    public readonly filteredFlows = computed(() => {
        const flows = this.flowsSignal();
        const filter = this.filterSignal();
        const labels = this.labelsStorage.labels();
        let filtered = flows;

        if (filter.searchTerm) {
            const term = filter.searchTerm.toLowerCase();
            filtered = filtered.filter((f) => {
                if (f.name.toLowerCase().includes(term)) return true;
                return (f.label_ids || []).some((id) => {
                    const label = labels.find((l) => l.id === id);
                    return (
                        label &&
                        (label.name.toLowerCase().includes(term) || label.full_path.toLowerCase().includes(term))
                    );
                });
            });
        }

        if (filter.includedFlowIds !== null) {
            const ids = new Set(filter.includedFlowIds);
            filtered = filtered.filter((f) => ids.has(f.id));
        }

        if (filter.includedLabelIds !== null) {
            const ids = new Set(filter.includedLabelIds);
            filtered = filtered.filter((f) => (f.label_ids ?? []).some((id) => ids.has(id)));
        }

        if (filter.customFilter) {
            const condition = filter.customFilter;
            filtered = filtered.filter((f) => evaluateCustomFilter(condition, f, labels));
        }

        if (filter.customConditions && filter.customConditions.length > 0) {
            filtered = filtered.filter((f) => evaluateFlowConditionGroups(filter.customConditions, f, labels));
        }

        return filtered.slice().sort(compareFlows(filter.sortOrder));
    });

    public readonly filteredTemplates = computed(() => {
        const templates = this.templatesSignal();
        const filter = this.filterSignal();
        if (!filter.searchTerm) return templates;
        const term = filter.searchTerm.toLowerCase();
        return templates.filter((t) => t.name.toLowerCase().includes(term));
    });

    // --- State Mutators ---
    public setFlows(flows: GraphDto[]) {
        this.flowsSignal.set(flows);
        this.flowsLoaded.set(true);
    }

    public setTemplates(templates: GraphDto[]) {
        this.templatesSignal.set(templates);
        this.templatesLoaded.set(true);
    }

    public setFilter(filter: FlowsFilterState): void {
        this.filterSignal.set(filter);
    }

    public patchFilter(patch: Partial<FlowsFilterState>): void {
        this.setFilter({ ...this.filterSignal(), ...patch });
    }

    public resetFilter(): void {
        this.setFilter(EMPTY_FLOWS_FILTER);
    }

    public getCurrentFilter(): FlowsFilterState {
        return this.filterSignal();
    }

    // --- Data Fetching Methods ---
    public getFlows(
        forceRefresh = false,
        labelFilter?: 'all' | 'unlabeled' | number
    ): Observable<GetGraphLightRequest[]> {
        const isFiltered = labelFilter !== undefined && labelFilter !== 'all';
        const params = this.buildLabelParams(labelFilter);

        // Only use cache for unfiltered "all" requests
        if (this.flowsLoaded() && !forceRefresh && !isFiltered) {
            return of(this.flowsSignal());
        }

        return this.flowsApiService.getGraphsLight(params).pipe(
            tap((flows) => {
                this.flowsSignal.set(flows);
                if (!isFiltered) {
                    this.flowsLoaded.set(true);
                }
            }),
            shareReplay(1),
            catchError((err) => {
                if (!isFiltered) this.flowsLoaded.set(false);
                return throwError(() => err);
            })
        );
    }

    private buildLabelParams(
        filter?: 'all' | 'unlabeled' | number
    ): { label_id?: number; no_label?: boolean } | undefined {
        if (!filter || filter === 'all') return undefined;
        if (filter === 'unlabeled') return { no_label: true };
        return { label_id: filter as number };
    }

    public getFlowTemplates(forceRefresh = false): Observable<GraphDto[]> {
        if (this.templatesLoaded() && !forceRefresh) {
            return of(this.templatesSignal());
        }
        return of(TEMPLATE_FLOWS).pipe(
            delay(500),
            tap((templates) => {
                this.setTemplates(templates);
            }),
            shareReplay(1)
        );
    }

    public getFlowById(id: number): Observable<GraphDto | undefined> {
        const cachedFlow = this.flowsSignal().find((flow) => flow.id === id) as GraphDto | undefined;
        if (cachedFlow) {
            return of(cachedFlow);
        }
        return this.flowsApiService.getGraphById(id).pipe(catchError(() => of(undefined)));
    }

    // --- CRUD Methods ---
    public createFlow(flowData: CreateGraphDtoRequest): Observable<GraphDto> {
        return this.flowsApiService.createGraph(flowData).pipe(
            tap((newFlow) => {
                this.addFlowToCache(newFlow);
            })
        );
    }

    public updateFlow(flowData: UpdateGraphDtoRequest): Observable<GraphDto> {
        return this.flowsApiService.updateGraph(flowData.id, flowData).pipe(
            tap((updatedFlow) => {
                const currentFlows = this.flowsSignal();
                const index = currentFlows.findIndex((f) => f.id === updatedFlow.id);
                if (index !== -1) {
                    const updatedFlowsList = [...currentFlows];
                    const cleanUpdate = Object.fromEntries(
                        Object.entries(updatedFlow).filter(([, v]) => v !== undefined)
                    ) as GraphDto;
                    updatedFlowsList[index] = { ...currentFlows[index], ...cleanUpdate };
                    this.flowsSignal.set(updatedFlowsList);
                }
            })
        );
    }

    public patchUpdateFlow(id: number, updateData: PatchGraphDtoRequest, saveVersion: number): Observable<GraphDto> {
        return this.flowsApiService.patchGraph(id, { ...updateData, save_version: saveVersion }).pipe(
            tap((updatedFlow) => {
                const currentFlows = this.flowsSignal();
                const index = currentFlows.findIndex((f) => f.id === updatedFlow.id);
                if (index !== -1) {
                    const updatedFlowsList = [...currentFlows];
                    updatedFlowsList[index] = { ...currentFlows[index], ...updatedFlow };
                    this.flowsSignal.set(updatedFlowsList);
                }
            })
        );
    }

    public updateFlowLabels(id: number, labelIds: number[], saveVersion?: number): Observable<GraphDto> {
        const body: PatchGraphDtoRequest = { label_ids: labelIds };
        if (saveVersion !== undefined) {
            body.save_version = saveVersion;
        }
        return this.flowsApiService.patchGraph(id, body).pipe(
            tap((updatedFlow) => {
                const currentFlows = this.flowsSignal();
                const index = currentFlows.findIndex((f) => f.id === updatedFlow.id);
                if (index !== -1) {
                    const updatedFlowsList = [...currentFlows];
                    const cleanUpdate = Object.fromEntries(
                        Object.entries(updatedFlow).filter(([, v]) => v !== undefined)
                    ) as GraphDto;
                    updatedFlowsList[index] = { ...currentFlows[index], ...cleanUpdate };
                    this.flowsSignal.set(updatedFlowsList);
                }
            })
        );
    }

    public copyFlow(
        sourceId: number,
        newName: string
    ): Observable<GraphDto & { warnings?: FileAccessDroppedWarning[] }> {
        return this.flowsApiService.copyGraph(sourceId, newName).pipe(tap((created) => this.addFlowToCache(created)));
    }

    // --- Bulk Delete ---
    public previewBulkDelete(ids: number[]): Observable<BulkDeleteResponse> {
        return this.flowsApiService.bulkDeleteGraphs(ids, { dryRun: true });
    }

    /**
     * Binning a flow stops its sessions that wait for approval, so the user is asked first: up front when the
     * caller's dry run reported such sessions (`waitingSessionsByFlowId`), else when the backend refuses for them.
     * Cancel bins nothing and emits nothing.
     */
    public bulkDelete(ids: number[], waitingSessionsByFlowId?: Record<number, number>): Observable<BulkDeleteResponse> {
        const knownWaitingSessions = ids.reduce((sum, id) => sum + (waitingSessionsByFlowId?.[id] ?? 0), 0);
        return this.waitingSessionsGuard
            .send(
                (stopWaitingSessions) => this.flowsApiService.bulkDeleteGraphs(ids, { stopWaitingSessions }),
                knownWaitingSessions,
                ids.length
            )
            .pipe(tap((response) => this.removeFromCache([...response.deleted_ids, ...response.not_found_ids])));
    }

    public removeFromCache(ids: number[]): void {
        if (ids.length === 0) return;
        const idSet = new Set(ids);
        const currentFlows = this.flowsSignal();
        this.flowsSignal.set(
            currentFlows
                .filter((f) => !idSet.has(f.id))
                .map((f) => {
                    if (!f.subflows?.length) return f;
                    const updatedSubflows = f.subflows.filter((s) => s.id === null || !idSet.has(s.id));
                    if (updatedSubflows.length === f.subflows.length) return f;
                    return { ...f, subflows: updatedSubflows };
                })
        );
        // Remove deleted flows from the selection
        const currentSelected = this.selectedFlowIds();
        if (currentSelected.some((selectedId) => idSet.has(selectedId))) {
            this.selectedFlowIds.set(currentSelected.filter((selectedId) => !idSet.has(selectedId)));
        }
        // Remove deleted flows from the active include/exclude filter
        const currentFilter = this.filterSignal();
        if (currentFilter.includedFlowIds !== null && currentFilter.includedFlowIds.some((fid) => idSet.has(fid))) {
            const remaining = currentFilter.includedFlowIds.filter((fid) => !idSet.has(fid));
            this.setFilter({
                ...currentFilter,
                includedFlowIds: remaining.length > 0 ? remaining : null,
            });
        }
    }

    // --- Cache Management ---
    public addFlowToCache(newFlow: GraphDto) {
        const currentFlows = this.flowsSignal();
        if (!currentFlows.some((f) => f.id === newFlow.id)) {
            this.flowsSignal.set([newFlow, ...currentFlows]);
        }
    }

    public setSelectMode(mode: boolean): void {
        this.selectMode.set(mode);
        if (!mode) {
            this.selectedFlowIds.set([]);
        }
    }

    public toggleFlowSelection(id: number): void {
        const current = this.selectedFlowIds();
        if (current.includes(id)) {
            this.selectedFlowIds.set(current.filter((item) => item !== id));
        } else {
            this.selectedFlowIds.set([...current, id]);
        }
    }

    public clearSelection(): void {
        this.selectedFlowIds.set([]);
    }

    public selectAllFlows(): void {
        const allFlowIds = this.filteredFlows().map((flow) => flow.id);
        this.selectedFlowIds.set(allFlowIds);
    }

    public deselectAllFlows(): void {
        this.selectedFlowIds.set([]);
    }

    public isAllFlowsSelected(): boolean {
        const allFlowIds = this.filteredFlows().map((flow) => flow.id);
        const selectedIds = this.selectedFlowIds();
        return allFlowIds.length > 0 && allFlowIds.every((id) => selectedIds.includes(id));
    }

    public toggleSelectAllFlows(): void {
        if (this.isAllFlowsSelected()) {
            this.deselectAllFlows();
        } else {
            this.selectAllFlows();
        }
    }

    clear(): void {
        this.flowsSignal.set([]);
        this.flowsLoaded.set(false);
        this.templatesSignal.set([]);
        this.templatesLoaded.set(false);
        this.filterSignal.set(EMPTY_FLOWS_FILTER);
        this.selectMode.set(false);
        this.selectedFlowIds.set([]);
        this.isDeleting.set(false);
    }
}
