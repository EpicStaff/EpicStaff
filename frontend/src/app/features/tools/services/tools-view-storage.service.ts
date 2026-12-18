import { computed, effect, Injectable, signal } from '@angular/core';
import { IncludeExcludeTab } from '@shared/components';
import { ActionCode } from '@shared/models';
import { StorageService } from '@shared/services';
import { Subject } from 'rxjs';

import { EMPTY_TOOLS_FILTER, ToolsFilterState, USAGE_DEPENDENT_SORTS } from '../models/tool-filter.model';

const SHOW_USAGE_AND_UNUSED_STORAGE_KEY = 'tools:showUsageAndUnused';

function readShowUsageAndUnusedFromStorage(): boolean {
    try {
        return localStorage.getItem(SHOW_USAGE_AND_UNUSED_STORAGE_KEY) === 'true';
    } catch {
        return false;
    }
}

export type ToolsBulkActionKind =
    | 'select-all'
    | 'delete-unused'
    | 'favorite'
    | 'duplicate'
    | 'delete-selected'
    | 'manage-labels'
    | 'open-include-exclude'
    | 'export-selected'
    | 'open-import'
    | 'open-create';

export interface ToolsBulkActionEvent {
    kind: ToolsBulkActionKind;
    /** For 'manage-labels': labels to add to any selected tool missing them. */
    addLabelIds?: number[];
    /** For 'manage-labels': labels to remove from any selected tool having them. */
    removeLabelIds?: number[];
    initialTab?: IncludeExcludeTab;
}

/** Minimal projection of a selected tool used by the page to compute the
 *  intersection / union of labels for the bulk "Manage Labels" dropdown. */
export interface SelectedToolMeta {
    id: number;
    labels: number[];
    /** The user's own actions on the tool; the bulk actions need them on every selected one. */
    entity_actions_allowed?: ActionCode[];
}

/**
 * Shared UI state for the tools list page:
 *  - selection set (shared across Custom / MCP tabs, cleared on tab switch),
 *  - the "Show usage & unused" toggle,
 *  - the filter menu / include-exclude / custom-filter state,
 *  - a bulk-action bus so the currently mounted list component executes the
 *    action against its own data + service.
 */
@Injectable({ providedIn: 'root' })
export class ToolsViewStorageService implements StorageService {
    private readonly _selectedIds = signal<Set<number>>(new Set());

    public readonly selectedIds = this._selectedIds.asReadonly();
    public readonly selectedCount = computed(() => this._selectedIds().size);
    public readonly hasSelection = computed(() => this._selectedIds().size > 0);

    public readonly showUsageAndUnused = signal<boolean>(readShowUsageAndUnusedFromStorage());

    private readonly _visibleToolIds = signal<number[]>([]);
    public readonly visibleToolIds = this._visibleToolIds.asReadonly();

    private readonly _selectedToolsMeta = signal<SelectedToolMeta[]>([]);
    /** Snapshot of the currently selected tools' label arrays; used by the
     *  page to compute common/partial label sets for the bulk dropdown. */
    public readonly selectedToolsMeta = this._selectedToolsMeta.asReadonly();

    public readonly selectMode = signal<boolean>(false);

    public readonly isAllVisibleSelected = computed(() => {
        const visible = this._visibleToolIds();
        if (visible.length === 0) return false;
        const selected = this._selectedIds();
        return visible.every((id) => selected.has(id));
    });

    private readonly _filter = signal<ToolsFilterState>({ ...EMPTY_TOOLS_FILTER });
    public readonly filter = this._filter.asReadonly();
    public readonly needsUsageData = computed(() => {
        if (this.showUsageAndUnused()) return true;
        const f = this._filter();
        return USAGE_DEPENDENT_SORTS.includes(f.sortOrder) || f.unusedOnly || f.usageBuckets.length > 0;
    });

    public readonly action$ = new Subject<ToolsBulkActionEvent>();

    constructor() {
        effect(() => {
            const value = this.showUsageAndUnused();
            try {
                localStorage.setItem(SHOW_USAGE_AND_UNUSED_STORAGE_KEY, String(value));
            } catch {
                /* ignore storage errors (e.g. private mode / quota) */
            }
        });
    }

    public isSelected(id: number): boolean {
        return this._selectedIds().has(id);
    }

    public setSelected(id: number, on: boolean): void {
        const next = new Set(this._selectedIds());
        if (on) next.add(id);
        else next.delete(id);
        this._selectedIds.set(next);
    }

    public selectMany(ids: number[]): void {
        const next = new Set(this._selectedIds());
        for (const id of ids) next.add(id);
        this._selectedIds.set(next);
    }

    public clearSelection(): void {
        if (this._selectedIds().size === 0) return;
        this._selectedIds.set(new Set());
        this._selectedToolsMeta.set([]);
    }

    public setVisibleToolIds(ids: number[]): void {
        this._visibleToolIds.set(ids);
    }

    public setSelectedToolsMeta(items: SelectedToolMeta[]): void {
        this._selectedToolsMeta.set(items);
    }

    public setSelectMode(mode: boolean): void {
        this.selectMode.set(mode);
        if (!mode) {
            this.clearSelection();
        }
    }

    public toggleSelectAllVisible(): void {
        if (this.isAllVisibleSelected()) {
            this.clearSelection();
        } else {
            this.selectMany(this._visibleToolIds());
        }
    }

    /**
     * Full-state reset invoked by `AppStorageService` on logout.
     * Wipes every in-memory signal back to its initial value.
     */
    public clear(): void {
        this._selectedIds.set(new Set());
        this._visibleToolIds.set([]);
        this._selectedToolsMeta.set([]);
        this.selectMode.set(false);
        // `showUsageAndUnused` intentionally NOT reset — it's a persisted UI preference
        // (stored in localStorage) that should survive logout
        this._filter.set({ ...EMPTY_TOOLS_FILTER });
    }

    public dispatch(event: ToolsBulkActionEvent): void {
        this.action$.next(event);
    }

    public patchFilter(patch: Partial<ToolsFilterState>): void {
        this._filter.update((current) => ({ ...current, ...patch }));
    }

    public resetFilter(): void {
        this._filter.set({ ...EMPTY_TOOLS_FILTER });
    }
}
