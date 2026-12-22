import { HttpErrorResponse } from '@angular/common/http';
import { computed, effect, inject, Injectable, signal, untracked } from '@angular/core';
import { ActionCode, GetMcpToolRequest, GetPythonCodeToolRequest } from '@shared/models';
import { extractServerMessage } from '@shared/utils';
import { Observable, of, Subscription } from 'rxjs';
import { finalize, map } from 'rxjs/operators';

import { wasHandledByForbiddenInterceptor } from '../../../core/interceptors/forbidden-interceptor-handled.util';
import { ToastService } from '../../../services/notifications';
import { ToolKind } from '../../tools/models/tool-card.model';
import { ToolSortOrder, UsageBucket } from '../../tools/models/tool-filter.model';
import { TOOL_LIST_MAX_LIMIT, ToolListPage, ToolListQuery, ToolListRow } from '../../tools/models/tool-list.model';
import { CustomToolsService } from '../../tools/services/custom-tools/custom-tools.service';
import { McpToolsService } from '../../tools/services/mcp-tools/mcp-tools.service';
import { ToolListApiService } from '../../tools/services/tool-list-api.service';
import { ToolsLabelsStorageService } from '../../tools/services/tools-labels-storage.service';
import { BranchToolNode, BranchTreeNode } from '../models/tree-node.model';
import { ExplorerMultiSelection } from '../utils/explorer-multi-selection';
import { AgentsPageStore } from './agents-page-store.service';
import { LabelScope, UNLABELED_FILTER_VALUE } from './label-scope';
import { SurfaceCatalogsStore } from './surface-catalogs-store.service';
import { DraggedTool } from './tool-drag.service';

/** A Python or MCP tool as the explorer's Tools section shows it. */
export interface ExplorerTool {
    kind: ToolKind;
    id: number;
    name: string;
    description: string;
    builtIn: boolean;
    labelIds: number[];
    /** Built-in labels (built-in Python tools only): shown and filtered by, never saved with `labelIds`. */
    builtInLabelIds: number[];
    /** Why this user cannot copy the tool, as the tool list says; null when they can or the list did not say. */
    copyBlockedReason: string | null;
    /** The user's own actions on the tool; absent when the server sent none (the role decides then). */
    entity_actions_allowed?: ActionCode[];
    /** The open tool only, exactly one set: the tool as the server sent it, which the editor panes open with. */
    pythonTool?: GetPythonCodeToolRequest;
    mcpTool?: GetMcpToolRequest;
}

export interface SelectedExplorerTool {
    tool: ExplorerTool;
}

/** The filter's Type tab: custom Python tools, built-in (Python) tools, MCP tools. */
export const TOOL_TYPE_OPTIONS: readonly { value: ToolTypeValue; label: string }[] = [
    { value: 'custom', label: 'Custom Python' },
    { value: 'built-in', label: 'Built-in' },
    { value: 'mcp', label: 'MCP' },
];

export type ToolTypeValue = 'custom' | 'built-in' | 'mcp';

/** What the page needs from the open tool editor pane. */
export interface ToolEditorHandle {
    flush(): Observable<boolean>;
    hold(held: boolean): void;
    /** Whether leaving now would lose something, without saving it. */
    hasUnsavedEdits(): boolean;
}

export function toolKey(kind: ToolKind, id: number): string {
    return `${kind}:${id}`;
}

/** Rows per page of the Tools section. */
export const TOOL_PAGE_SIZE = 50;
/** Filters and the search wait this long after the last change before asking the server. */
const QUERY_DEBOUNCE_MS = 250;

/** The pages loaded so far for the current filters. */
interface ToolListState {
    rows: ExplorerTool[];
    /** Rows the server sent (duplicates included): the next page's offset. */
    received: number;
    count: number;
    hasMore: boolean;
    hasTools: boolean;
    hasExportableTools: boolean;
}

type ToolDto = GetPythonCodeToolRequest | GetMcpToolRequest;

function sameQuery(a: ToolListQuery, b: ToolListQuery): boolean {
    return JSON.stringify(a) === JSON.stringify(b);
}

/** Adds `rows` after `current`, leaving out a tool already listed (a page boundary can move between requests). */
function appendUnique(current: ExplorerTool[], rows: ExplorerTool[]): ExplorerTool[] {
    const seen = new Set(current.map((tool) => toolKey(tool.kind, tool.id)));
    const added = rows.filter((tool) => {
        const key = toolKey(tool.kind, tool.id);
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
    });
    return [...current, ...added];
}

function rowToTool(row: ToolListRow): ExplorerTool {
    return {
        kind: row.kind,
        id: row.id,
        name: row.name,
        description: row.description,
        builtIn: row.built_in,
        labelIds: row.labels,
        builtInLabelIds: row.built_in_labels,
        copyBlockedReason: row.copy_blocked_reason,
        entity_actions_allowed: row.entity_actions_allowed,
    };
}

/**
 * Tools for the Agents page explorer: pages of the server's tool list (filtered, sorted and searched by the server),
 * the open tool fetched on its own, and label edits.
 */
@Injectable()
export class ExplorerToolsStore {
    /** Ticked Type options (`TOOL_TYPE_OPTIONS` values); none ticked shows every type, as on the Tools page. */
    readonly typeFilter = signal<ToolTypeValue[]>([]);
    /** The Tools page's Usage filter: ticked buckets (any of them), or "Not Used". */
    readonly usageBuckets = signal<UsageBucket[]>([]);
    readonly unusedOnly = signal<boolean>(false);
    /** Browse-only (`app-explorer-browser`): rows have no ⋮ and nothing edits tools or labels. */
    readonly readOnly = signal<boolean>(false);
    /** The Tools page's sort; 'default' keeps custom → built-in → MCP, by name. Kept while on the page. */
    readonly sortOrder = signal<ToolSortOrder>('default');

    private readonly customTools = inject(CustomToolsService);
    private readonly mcpTools = inject(McpToolsService);
    private readonly toolList = inject(ToolListApiService);
    private readonly labelsStore = inject(ToolsLabelsStorageService);
    private readonly pageStore = inject(AgentsPageStore);
    private readonly catalogs = inject(SurfaceCatalogsStore);
    private readonly toast = inject(ToastService);

    /** Counts started tool drafts: each one is a new, empty editor. */
    private readonly draftSequence = signal<number>(0);
    /** The tool the latest draft was created as: its editor stays the same one, not rebuilt. */
    private readonly createdFromDraft = signal<{ kind: ToolKind; id: number; sequence: number } | null>(null);

    private readonly requested = signal<boolean>(false);
    private readonly list = signal<ToolListState | null>(null);
    private readonly listFailed = signal<boolean>(false);
    private readonly fetching = signal<boolean>(false);
    private readonly loadingMoreState = signal<boolean>(false);
    private readonly loadMoreFailedState = signal<boolean>(false);
    private firstPageRequest?: Subscription;
    private nextPageRequest?: Subscription;
    /** Label lists the store PATCHes itself (a new tool's draft labels), by `toolKey`, until the server answers. */
    private readonly labelPatchesInFlight = new Set<string>();
    /** Counts writes of the open tool's saved state, so a fetch that started before one does not overwrite it. */
    private openToolWrites = 0;
    /** Tools fetched past the loaded pages (by "Select all" or "Select all" in export), by `toolKey`. */
    private readonly fetchedBeyondPages = signal<ReadonlyMap<string, ExplorerTool>>(new Map());

    /** The first load only: a reload after a save keeps the tree on screen. */
    readonly loading = computed<boolean>(() => this.list() === null && this.fetching());
    readonly failed = computed<boolean>(() => this.list() === null && this.listFailed());
    /** A next page is on its way. */
    readonly loadingMore = this.loadingMoreState.asReadonly();
    /** The last next page failed to load; `loadMore` tries again. */
    readonly loadMoreFailed = this.loadMoreFailedState.asReadonly();
    /** A first page or a next page is on its way. */
    readonly busy = computed<boolean>(() => this.fetching() || this.loadingMoreState());
    /** The server has more rows for these filters than are loaded. */
    readonly hasMore = computed<boolean>(() => this.list()?.hasMore ?? false);
    /** The tools matching the filters on the server, loaded or not. */
    readonly matchingCount = computed<number>(() => this.list()?.count ?? 0);
    /** Whether the organization has any tool, filters aside. */
    readonly hasTools = computed<boolean>(() => this.list()?.hasTools ?? false);
    readonly hasExportableTools = computed<boolean>(() => this.list()?.hasExportableTools ?? false);

    /**
     * Label lists written locally that the loaded rows may not show yet, by `toolKey`. The server replaces a tool's
     * labels with the list it is sent, so each change must build on the previous one even before the reload lands.
     */
    private readonly labelOverrides = signal<ReadonlyMap<string, number[]>>(new Map());

    /** The loaded rows, in the server's order, with the label edits not reloaded yet. */
    readonly tools = computed<ExplorerTool[]>(() => {
        const overrides = this.labelOverrides();
        return (this.list()?.rows ?? []).map((tool) => this.withLabelOverride(tool, overrides));
    });

    /** Every tool known by `toolKey`: the loaded rows, and those fetched beyond them. */
    private readonly toolsByKey = computed<ReadonlyMap<string, ExplorerTool>>(() => {
        const overrides = this.labelOverrides();
        const beyond = [...this.fetchedBeyondPages()].map(
            ([key, tool]) => [key, this.withLabelOverride(tool, overrides)] as const
        );
        return new Map([...beyond, ...this.tools().map((tool) => [toolKey(tool.kind, tool.id), tool] as const)]);
    });

    /** The open tool's key, while a tool row is selected. */
    private readonly openToolKey = computed<{ kind: ToolKind; id: number } | undefined>(
        () => {
            const selection = this.pageStore.selectedNode();
            return selection.kind === 'tool' ? { kind: selection.toolKind, id: selection.id } : undefined;
        },
        { equal: (a, b) => a?.kind === b?.kind && a?.id === b?.id }
    );
    /** The open tool in full, as fetched or as its editor last saved it; see `openToolKey` for which tool is open. */
    private readonly openToolDto = signal<{ kind: ToolKind; dto: ToolDto } | null>(null);
    /** Fetches the open tool for its editor pane; an id that no longer exists (404) closes the pane. */
    private readonly fetchOpenTool = effect((onCleanup) => {
        const open = this.openToolKey();
        if (!open) return;
        const detail$: Observable<ToolDto> =
            open.kind === 'mcp'
                ? this.mcpTools.getMcpToolById(open.id)
                : this.customTools.getPythonCodeToolById(open.id);
        const writesAtRequest = this.openToolWrites;
        const subscription = detail$.subscribe({
            next: (dto) => {
                // The editor saved meanwhile: its reply is newer than this one.
                if (this.openToolWrites !== writesAtRequest) return;
                this.openToolDto.set({ kind: open.kind, dto });
            },
            error: (err: unknown) => {
                if (err instanceof HttpErrorResponse && err.status === 404) {
                    this.pageStore.clearSelection();
                    return;
                }
                if (wasHandledByForbiddenInterceptor(err)) return;
                this.toast.error(extractServerMessage(err) ?? 'Failed to load the tool.');
            },
        });
        onCleanup(() => subscription.unsubscribe());
    });

    readonly selectedTool = computed<SelectedExplorerTool | null>(() => {
        const key = this.openToolKey();
        if (!key) return null;
        const open = this.openToolDto();
        if (open?.kind !== key.kind || open.dto.id !== key.id) return null;
        const dto = open.dto;
        const labels = this.labelOverrides().get(toolKey(key.kind, key.id)) ?? dto.labels;
        if (key.kind === 'mcp') {
            const mcpTool = { ...(dto as GetMcpToolRequest), labels };
            return {
                tool: {
                    kind: 'mcp',
                    id: mcpTool.id,
                    name: mcpTool.name,
                    description: '',
                    builtIn: false,
                    labelIds: labels,
                    builtInLabelIds: [],
                    copyBlockedReason: null,
                    entity_actions_allowed: mcpTool.entity_actions_allowed,
                    mcpTool,
                },
            };
        }
        const pythonTool = { ...(dto as GetPythonCodeToolRequest), labels };
        return {
            tool: {
                kind: 'custom',
                id: pythonTool.id,
                name: pythonTool.name,
                description: pythonTool.description,
                builtIn: pythonTool.built_in,
                labelIds: labels,
                builtInLabelIds: pythonTool.built_in_labels,
                copyBlockedReason: null,
                entity_actions_allowed: pythonTool.entity_actions_allowed,
                pythonTool,
            },
        };
    });

    /** The tool label tree and the tools' labels: filter, picker, and optimistic label edits. */
    readonly labels = new LabelScope(this.labelsStore, {
        items: computed(() => {
            const byKey = this.toolsByKey();
            const open = this.selectedTool()?.tool;
            const tools = [...byKey.values()];
            if (open && !byKey.has(toolKey(open.kind, open.id))) tools.push(open);
            return tools.map((tool) => ({
                key: toolKey(tool.kind, tool.id),
                labelIds: tool.labelIds,
                builtInLabelIds: tool.builtInLabelIds,
            }));
        }),
        setLocal: (labels) => this.labelOverrides.update((current) => new Map([...current, ...labels])),
        save: (key, labelIds) => {
            const [kind, id] = key.split(':');
            return kind === 'mcp'
                ? this.mcpTools.patchMcpTool(Number(id), { labels: labelIds })
                : this.customTools.patchPythonCodeTool(Number(id), { labels: labelIds });
        },
        noun: { one: 'tool', many: 'tools' },
    });

    /** The filters, sort and search as they are set now, in the server's terms. */
    private readonly currentQuery = computed<ToolListQuery>(
        () => {
            const ticked = this.labels.filter();
            return {
                search: this.pageStore.search().trim(),
                type: this.typeFilter(),
                usage: this.unusedOnly() ? ['unused'] : this.usageBuckets(),
                // Temporary ids (a label still being created) are not on the server yet.
                labels: ticked
                    .filter((value) => value !== UNLABELED_FILTER_VALUE)
                    .map(Number)
                    .filter((id) => id > 0),
                unlabeled: ticked.includes(UNLABELED_FILTER_VALUE),
                sort: this.sortOrder(),
            };
        },
        { equal: sameQuery }
    );
    /**
     * The query the list is loaded for: `currentQuery` once changes pause, so typing or ticking several filters asks
     * the server once. A change loads the list from its first page.
     */
    private readonly appliedQuery = signal<ToolListQuery>(
        untracked(() => this.currentQuery()),
        { equal: sameQuery }
    );
    readonly listQuery = this.appliedQuery.asReadonly();
    private readonly debounceQuery = effect((onCleanup) => {
        const query = this.currentQuery();
        const timer = setTimeout(() => this.appliedQuery.set(query), QUERY_DEBOUNCE_MS);
        onCleanup(() => clearTimeout(timer));
    });

    /** One row per loaded tool, in the server's order. */
    readonly tree = computed<BranchTreeNode[]>(() => this.tools().map((tool) => this.toNode(tool)));

    /** The tool rows in the order shown, for Shift + click ranges. */
    private readonly visibleToolKeys = computed<string[]>(() =>
        this.tools().map((tool) => toolKey(tool.kind, tool.id))
    );
    readonly visibleToolCount = computed<number>(() => this.visibleToolKeys().length);

    /** Tools picked with Ctrl/Cmd + click, Shift + click or "Select all", by `toolKey`. */
    private readonly multiSelection = new ExplorerMultiSelection(() => this.visibleToolKeys());

    /** The multi-selected tools; a change of filters, sort or search clears the selection. */
    readonly selectedTools = computed<ExplorerTool[]>(() => this.knownTools(this.multiSelection.keys()));

    /** The rows show checkboxes to tick for export; a tick stays while a filter or the search hides its tool. */
    readonly exportMode = signal<boolean>(false);
    /** The tools ticked for export, by `toolKey`; apart from the multi-selection. */
    readonly exportTicks = new ExplorerMultiSelection(() => this.visibleToolKeys());
    /** The ticked tools that still exist, hidden ones included. */
    readonly toolsToExport = computed<ExplorerTool[]>(() => this.knownTools(this.exportTicks.keys()));
    /** The filters "Select all" in export last ticked every matching tool for. */
    private readonly tickedAllFor = signal<ToolListQuery | null>(null);
    readonly allVisibleTicked = computed<boolean>(() => {
        const keys = this.tools()
            .filter((tool) => !tool.builtIn)
            .map((tool) => toolKey(tool.kind, tool.id));
        return (
            keys.length > 0 &&
            keys.every((key) => this.exportTicks.has(key)) &&
            (!this.hasMore() || this.tickedAllFor() === this.listQuery())
        );
    });

    /**
     * The editor pane to show and its identity: a new key builds a new editor. A draft keeps its key once it is
     * created, so the editor (and its cursor) stays while the new tool is selected.
     */
    readonly toolEditor = computed<{ key: string; kind: ToolKind } | null>(() => {
        const selection = this.pageStore.selectedNode();
        if (selection.kind === 'draft-tool') {
            return { key: `draft:${this.draftSequence()}`, kind: selection.toolKind };
        }
        if (selection.kind !== 'tool') return null;
        const created = this.createdFromDraft();
        if (created && created.kind === selection.toolKind && created.id === selection.id) {
            return { key: `draft:${created.sequence}`, kind: selection.toolKind };
        }
        return this.selectedTool() ? { key: `${selection.toolKind}:${selection.id}`, kind: selection.toolKind } : null;
    });

    /** The draft being written, read once by its editor pane. */
    readonly draftTool = computed<{ kind: ToolKind; labelIds: number[] } | null>(() => {
        const selection = this.pageStore.selectedNode();
        return selection.kind === 'draft-tool' ? { kind: selection.toolKind, labelIds: selection.labelIds } : null;
    });

    /**
     * The tools the section's actions ("Labels…", "Delete selected") apply to: the multi-selection, or else the tool
     * open in the pane.
     */
    readonly actionTools = computed<ExplorerTool[]>(() => {
        const selected = this.selectedTools();
        if (selected.length > 0) return selected;
        const open = this.selectedTool();
        return open ? [open.tool] : [];
    });

    /** `actionTools` as label keys, for "Labels…" in the section ⋮. */
    readonly actionToolKeys = computed<string[]>(() => this.actionTools().map((tool) => toolKey(tool.kind, tool.id)));

    private editor: ToolEditorHandle | null = null;

    /**
     * New filters, sort or search: the list starts over from its first page, and the selection clears. Tools fetched
     * beyond the pages are dropped too, except those ticked for export (a tick outlives a filter hiding its tool).
     */
    private readonly fetchOnQueryChange = effect(() => {
        if (!this.requested()) return;
        const query = this.listQuery();
        untracked(() => {
            this.multiSelection.clear();
            const ticked = this.exportTicks.keys();
            this.fetchedBeyondPages.update((current) => new Map([...current].filter(([key]) => ticked.has(key))));
            this.fetchFirstPage(query, TOOL_PAGE_SIZE);
        });
    });

    /** Starts the first load (and the labels); later calls do nothing. */
    load(): void {
        if (this.requested()) return;
        this.labels.load();
        this.requested.set(true);
    }

    /** Loads the list again from the top, as many rows as are loaded now (up to the server's page cap). */
    reload(): void {
        if (!this.requested()) return;
        const received = this.list()?.received ?? 0;
        this.fetchFirstPage(this.listQuery(), Math.min(Math.max(received, TOOL_PAGE_SIZE), TOOL_LIST_MAX_LIMIT));
    }

    /** The next page, when there is one and none is on its way. */
    loadMore(): void {
        const list = this.list();
        if (!list?.hasMore || this.fetching() || this.loadingMoreState()) return;
        this.loadingMoreState.set(true);
        this.loadMoreFailedState.set(false);
        this.nextPageRequest = this.toolList
            .getToolList({ ...this.listQuery(), limit: TOOL_PAGE_SIZE, offset: list.received })
            .subscribe({
                next: (page) => {
                    this.loadingMoreState.set(false);
                    this.list.update((current) =>
                        current
                            ? {
                                  ...this.stateFrom(page, current.received + page.results.length),
                                  rows: appendUnique(current.rows, page.results.map(rowToTool)),
                              }
                            : current
                    );
                },
                error: (err: unknown) => {
                    this.loadingMoreState.set(false);
                    this.loadMoreFailedState.set(true);
                    if (!wasHandledByForbiddenInterceptor(err)) {
                        this.toast.error(extractServerMessage(err) ?? 'Failed to load more tools.');
                    }
                },
            });
    }

    /**
     * Every tool matching the filters (or `query`), up to the server's page cap; past it a toast says only the first
     * ones are included.
     */
    fetchAllMatching(query: ToolListQuery = this.listQuery()): Observable<ExplorerTool[]> {
        return this.toolList.getToolList({ ...query, limit: TOOL_LIST_MAX_LIMIT, offset: 0 }).pipe(
            map((page) => {
                if (page.count > TOOL_LIST_MAX_LIMIT) {
                    this.toast.info(`Only the first ${TOOL_LIST_MAX_LIMIT} of ${page.count} tools are included.`);
                }
                const tools = page.results.map(rowToTool);
                // A reply for filters no longer applied would bring back what a filter change dropped.
                if (query !== this.listQuery()) return tools;
                this.fetchedBeyondPages.update(
                    (current) =>
                        new Map([...current, ...tools.map((tool) => [toolKey(tool.kind, tool.id), tool] as const)])
                );
                return tools;
            })
        );
    }

    /** Puts every tool matching the filters and search in the multi-selection. */
    selectAllVisible(): void {
        const query = this.listQuery();
        this.fetchAllMatching(query).subscribe({
            next: (tools) => {
                // The filters changed meanwhile: these tools are not the ones shown.
                if (this.listQuery() !== query) return;
                this.multiSelection.selectAll(tools.map((tool) => toolKey(tool.kind, tool.id)));
            },
            error: (err: unknown) => this.toast.error(extractServerMessage(err) ?? 'Failed to select the tools.'),
        });
    }

    /** Opens an empty editor for a new tool. While labels are ticked in the filter, the tool gets them once created. */
    beginCreateTool(kind: ToolKind): void {
        const labelIds = this.labels.filterLabelIds();
        this.createdFromDraft.set(null);
        this.draftSequence.update((sequence) => sequence + 1);
        this.pageStore.selectDraftTool(kind, labelIds);
    }

    /**
     * The draft's first save created the tool: it gets the draft's labels, is selected, and the list reloads to show
     * it.
     */
    draftCreated(kind: ToolKind, created: ToolDto, labelIds: number[]): void {
        this.createdFromDraft.set({ kind, id: created.id, sequence: this.draftSequence() });
        this.catalogs.reloadLoadedCatalogs();
        this.pageStore.selectTool(kind, created.id);
        this.openToolWrites++;
        this.openToolDto.set({ kind, dto: created });
        if (labelIds.length === 0) {
            this.reload();
            return;
        }
        this.setLabelOverride(kind, created.id, labelIds);
        const key = toolKey(kind, created.id);
        this.labelPatchesInFlight.add(key);
        const patch$: Observable<unknown> =
            kind === 'mcp'
                ? this.mcpTools.patchMcpTool(created.id, { labels: labelIds })
                : this.customTools.patchPythonCodeTool(created.id, { labels: labelIds });
        patch$.pipe(finalize(() => this.labelPatchesInFlight.delete(key))).subscribe({
            next: () => this.reload(),
            error: (err: unknown) => {
                this.toast.error(extractServerMessage(err) ?? `Failed to add the label to "${created.name}".`);
                this.reload();
            },
        });
    }

    /** The open editor pane registers how to save its pending edits; the returned function unregisters it. */
    registerEditor(editor: ToolEditorHandle): () => void {
        this.editor = editor;
        return () => {
            if (this.editor === editor) this.editor = null;
        };
    }

    /** Saves the open editor's pending edits; true when nothing is left unsaved. */
    flushEditor(): Observable<boolean> {
        return this.editor ? this.editor.flush() : of(true);
    }

    /** Whether the open editor holds edits that are not stored yet. */
    hasUnsavedEditorEdits(): boolean {
        return this.editor?.hasUnsavedEdits() ?? false;
    }

    holdEditor(held: boolean): void {
        this.editor?.hold(held);
    }

    /** After a save: the open tool is shown as the server stored it at once, so reopening it never shows the old one. */
    toolSaved(kind: ToolKind, tool: ToolDto): void {
        const open = this.openToolKey();
        if (open?.kind === kind && open.id === tool.id) {
            this.openToolWrites++;
            this.openToolDto.set({ kind, dto: tool });
        }
        this.afterToolChanged();
    }

    /**
     * After a save or an import: reload, so the tree shows names and labels, and so do the surface cards' tool
     * catalogs (a tool's required settings live there).
     */
    afterToolChanged(): void {
        this.reload();
        this.catalogs.reloadLoadedCatalogs();
    }

    /** Records a tool's new label list at once, so the tree and the next label change see it before the reload. */
    setLabelOverride(kind: ToolKind, id: number, labels: number[]): void {
        this.labelOverrides.update((current) => new Map(current).set(toolKey(kind, id), labels));
    }

    // ---- multi-selection of tool rows (Ctrl/Cmd + click, Shift + click), keyed by kind and id ----

    isMultiSelected(kind: ToolKind, id: number): boolean {
        return this.multiSelection.has(toolKey(kind, id));
    }

    toggleMultiSelected(kind: ToolKind, id: number): void {
        this.multiSelection.toggle(toolKey(kind, id));
    }

    selectRangeTo(kind: ToolKind, id: number): void {
        this.multiSelection.selectRangeTo(toolKey(kind, id));
    }

    clearMultiSelection(anchorKind?: ToolKind, anchorId?: number): void {
        this.multiSelection.clear(
            anchorKind !== undefined && anchorId !== undefined ? toolKey(anchorKind, anchorId) : undefined
        );
    }

    // ---- export mode: ticking tools to export together ----

    /** Opens the section too, as its header's ⋮ also works while it is collapsed. */
    startExport(): void {
        this.exportTicks.clear();
        // Else "Delete selected" would still act on highlighted rows other than the ticked ones.
        this.multiSelection.clear();
        this.exportMode.set(true);
        if (!this.pageStore.isSectionExpanded('tools')) this.pageStore.toggleSection('tools');
    }

    cancelExport(): void {
        this.exportMode.set(false);
        this.exportTicks.clear();
    }

    /** Ticks every exportable tool matching the filters, loaded or not; with all of them ticked, unticks everything. */
    toggleTickAll(): void {
        if (this.allVisibleTicked()) {
            this.exportTicks.clear();
            return;
        }
        const query = this.listQuery();
        this.fetchAllMatching(query).subscribe({
            next: (tools) => {
                if (this.listQuery() !== query) return;
                const keys = tools.filter((tool) => !tool.builtIn).map((tool) => toolKey(tool.kind, tool.id));
                this.exportTicks.selectAll([...this.exportTicks.keys(), ...keys]);
                this.tickedAllFor.set(query);
            },
            error: (err: unknown) => this.toast.error(extractServerMessage(err) ?? 'Failed to select the tools.'),
        });
    }

    /** What dragging this tool drags: the selected tools when the tool is in it, else the tool alone. */
    dragSetFor(kind: ToolKind, id: number): DraggedTool[] {
        const tool = this.findTool(kind, id);
        const tools = this.isMultiSelected(kind, id) ? this.selectedTools() : tool ? [tool] : [];
        return tools.map(({ kind, id, name, description, builtIn }) => ({ kind, id, name, description, builtIn }));
    }

    /** After a copy or a create: reload and select the new tool. */
    showNewTool(kind: ToolKind, created: { id: number }): void {
        this.pageStore.selectTool(kind, created.id);
        this.reload();
        this.catalogs.reloadLoadedCatalogs();
    }

    /** After tools were moved to the recycle bin: they leave the selection, and the pane if it showed one. */
    afterToolsDeleted(tools: { kind: ToolKind; id: number }[]): void {
        const keys = tools.map((tool) => toolKey(tool.kind, tool.id));
        this.multiSelection.remove(keys);
        this.exportTicks.remove(keys);
        this.fetchedBeyondPages.update((current) => new Map([...current].filter(([key]) => !keys.includes(key))));
        const selection = this.pageStore.selectedNode();
        if (
            selection.kind === 'tool' &&
            tools.some((tool) => tool.kind === selection.toolKind && tool.id === selection.id)
        ) {
            this.pageStore.clearSelection();
        }
        this.reload();
        this.catalogs.reloadLoadedCatalogs();
    }

    /** Looks a tool up by kind and id among the loaded ones and the open one. */
    findTool(kind: ToolKind, id: number): ExplorerTool | null {
        const known = this.toolsByKey().get(toolKey(kind, id));
        if (known) return known;
        const open = this.selectedTool()?.tool;
        return open?.kind === kind && open.id === id ? open : null;
    }

    toNode(tool: ExplorerTool): BranchToolNode {
        return {
            kind: 'tool',
            toolKind: tool.kind,
            toolId: tool.id,
            label: tool.name,
            description: tool.description,
            builtIn: tool.builtIn,
        };
    }

    /** Loads the first `limit` rows for `query`, replacing what is loaded; the request it replaces is dropped. */
    private fetchFirstPage(query: ToolListQuery, limit: number): void {
        this.firstPageRequest?.unsubscribe();
        this.nextPageRequest?.unsubscribe();
        this.loadingMoreState.set(false);
        this.loadMoreFailedState.set(false);
        this.fetching.set(true);
        const overridesAtRequest = this.labelOverrides();
        const outstandingAtRequest = new Set(
            [...overridesAtRequest.keys()].filter((key) => this.labelSaveOutstanding(key))
        );
        this.firstPageRequest = this.toolList.getToolList({ ...query, limit, offset: 0 }).subscribe({
            next: (page) => {
                this.fetching.set(false);
                this.listFailed.set(false);
                const pageKeys = new Set(page.results.map((row) => toolKey(row.kind, row.id)));
                const overrides = this.labelOverrides();
                // The open tool and the tools beyond the pages are not reloaded: they keep the edits themselves.
                this.foldLabelOverrides(overrides);
                // The page shows an edit only once the server held it before the request: else the edit stays.
                this.labelOverrides.set(
                    new Map(
                        [...overrides].filter(
                            ([key, labels]) =>
                                !pageKeys.has(key) ||
                                outstandingAtRequest.has(key) ||
                                overridesAtRequest.get(key) !== labels ||
                                this.labelSaveOutstanding(key)
                        )
                    )
                );
                this.list.set({
                    ...this.stateFrom(page, page.results.length),
                    rows: appendUnique([], page.results.map(rowToTool)),
                });
            },
            error: (err: unknown) => {
                this.fetching.set(false);
                if (this.list() === null) {
                    this.listFailed.set(true);
                    return;
                }
                if (wasHandledByForbiddenInterceptor(err)) return;
                this.toast.error('Failed to reload the tools; the list shown may be out of date.');
            },
        });
    }

    private stateFrom(page: ToolListPage, received: number): Omit<ToolListState, 'rows'> {
        return {
            received,
            count: page.count,
            hasMore: page.next !== null && received < page.count,
            hasTools: page.has_tools,
            hasExportableTools: page.has_exportable_tools,
        };
    }

    /** Whether a tool's label list may not be on the server yet (waiting, or being sent). */
    private labelSaveOutstanding(key: string): boolean {
        return this.labels.hasUnsavedChange(key) || this.labelPatchesInFlight.has(key);
    }

    /** Writes the label edits into the open tool and the tools fetched beyond the pages. */
    private foldLabelOverrides(overrides: ReadonlyMap<string, number[]>): void {
        if (overrides.size === 0) return;
        this.openToolDto.update((open) => {
            const labels = open ? overrides.get(toolKey(open.kind, open.dto.id)) : undefined;
            return open && labels ? { kind: open.kind, dto: { ...open.dto, labels } } : open;
        });
        this.fetchedBeyondPages.update(
            (current) =>
                new Map([...current].map(([key, tool]) => [key, this.withLabelOverride(tool, overrides)] as const))
        );
    }

    private withLabelOverride(tool: ExplorerTool, overrides: ReadonlyMap<string, number[]>): ExplorerTool {
        const labelIds = overrides.get(toolKey(tool.kind, tool.id));
        return labelIds ? { ...tool, labelIds } : tool;
    }

    /** The known tools among `keys`. */
    private knownTools(keys: ReadonlySet<string>): ExplorerTool[] {
        const byKey = this.toolsByKey();
        return [...keys].map((key) => byKey.get(key)).filter((tool): tool is ExplorerTool => tool !== undefined);
    }
}
