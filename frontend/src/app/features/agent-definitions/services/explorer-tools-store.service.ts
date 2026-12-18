import { computed, effect, inject, Injectable, linkedSignal, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { GetMcpToolRequest, GetPythonCodeToolRequest, LabelDto } from '@shared/models';
import { extractServerMessage } from '@shared/utils';
import { forkJoin, Observable, of } from 'rxjs';
import { map, tap } from 'rxjs/operators';

import { wasHandledByForbiddenInterceptor } from '../../../core/interceptors/forbidden-interceptor-handled.util';
import { ToastService } from '../../../services/notifications';
import { GetBulkToolUsageItem } from '../../tools/models/tool-config.model';
import {
    EMPTY_TOOLS_FILTER,
    ToolsFilterState,
    ToolSortOrder,
    USAGE_DEPENDENT_SORTS,
    UsageBucket,
} from '../../tools/models/tool-filter.model';
import { ToolKind } from '../../tools/pages/tools-list-page/components/tool-card/tool-card.model';
import { CustomToolsPort } from '../../tools/pages/tools-list-page/components/tools-list/custom-tools.port';
import { McpToolsPort } from '../../tools/pages/tools-list-page/components/tools-list/mcp-tools.port';
import { CustomToolsService } from '../../tools/services/custom-tools/custom-tools.service';
import { McpToolsService } from '../../tools/services/mcp-tools/mcp-tools.service';
import { ToolsLabelsStorageService } from '../../tools/services/tools-labels-storage.service';
import {
    compareTools,
    matchesToolFilter,
    ToolFilterAdapter,
    ToolFilterContext,
} from '../../tools/utils/tools-cards.util';
import { BranchToolNode, BranchTreeNode } from '../models/tree-node.model';
import { ExplorerMultiSelection } from '../utils/explorer-multi-selection';
import { AgentsPageStore } from './agents-page-store.service';
import { LabelScope } from './label-scope';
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
    /** Exactly one is set: the tool as the server sent it, which the editor panes open with. */
    pythonTool?: GetPythonCodeToolRequest;
    mcpTool?: GetMcpToolRequest;
}

interface LoadedTools {
    python: GetPythonCodeToolRequest[];
    mcp: GetMcpToolRequest[];
    labels: LabelDto[];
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

function toolType(tool: ExplorerTool): ToolTypeValue {
    if (tool.kind === 'mcp') return 'mcp';
    return tool.builtIn ? 'built-in' : 'custom';
}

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

/** Order inside a folder: custom Python tools, then built-in Python tools, then MCP tools. */
function toolOrderGroup(tool: ExplorerTool): number {
    if (tool.kind === 'mcp') return 2;
    return tool.builtIn ? 1 : 0;
}

/** Tools for the Agents page explorer: loads them on first use, filters them (type, usage, labels, search), and edits their labels. */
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
    private readonly labelsStore = inject(ToolsLabelsStorageService);
    private readonly pageStore = inject(AgentsPageStore);
    private readonly catalogs = inject(SurfaceCatalogsStore);

    private readonly toast = inject(ToastService);

    /** Counts started tool drafts: each one is a new, empty editor. */
    private readonly draftSequence = signal<number>(0);
    /** The tool the latest draft was created as: its editor stays the same one, not rebuilt. */
    private readonly createdFromDraft = signal<{ kind: ToolKind; id: number; sequence: number } | null>(null);

    /** Tools picked with Ctrl/Cmd + click or Shift + click, by `toolKey`, in the tree's order. */
    private readonly multiSelection = new ExplorerMultiSelection(() => this.visibleToolKeys());

    /** The multi-selected tools now shown: the section's actions leave out those a filter or the search hides. */
    readonly selectedTools = computed<ExplorerTool[]>(() =>
        this.visibleTools().filter((tool) => this.multiSelection.has(toolKey(tool.kind, tool.id)))
    );

    /** The rows show checkboxes to tick for export; a tick stays while a filter or the search hides its tool. */
    readonly exportMode = signal<boolean>(false);
    /** The tools ticked for export, by `toolKey`; apart from the multi-selection. */
    readonly exportTicks = new ExplorerMultiSelection(() => this.visibleToolKeys());
    /** The ticked tools that still exist, hidden ones included. */
    readonly toolsToExport = computed<ExplorerTool[]>(() =>
        this.tools().filter((tool) => this.exportTicks.has(toolKey(tool.kind, tool.id)))
    );
    readonly hasExportableTools = computed<boolean>(() => this.tools().some((tool) => !tool.builtIn));
    /** The tools now shown that can be ticked. */
    private readonly visibleExportKeys = computed<string[]>(() =>
        this.visibleTools()
            .filter((tool) => !tool.builtIn)
            .map((tool) => toolKey(tool.kind, tool.id))
    );
    readonly allVisibleTicked = computed<boolean>(() => {
        const keys = this.visibleExportKeys();
        return keys.length > 0 && keys.every((key) => this.exportTicks.has(key));
    });

    private readonly requested = signal<boolean>(false);
    private readonly customPort = inject(CustomToolsPort);
    private readonly mcpPort = inject(McpToolsPort);
    /** Bulk usage counts by `toolKey`, from the Tools page ports. */
    private readonly usage = signal<ReadonlyMap<string, GetBulkToolUsageItem>>(new Map());
    private readonly needsUsage = computed(
        () =>
            this.usageBuckets().length > 0 ||
            this.unusedOnly() ||
            (USAGE_DEPENDENT_SORTS as readonly ToolSortOrder[]).includes(this.sortOrder())
    );
    private editor: ToolEditorHandle | null = null;

    private readonly data = rxResource({
        params: () => (this.requested() ? true : undefined),
        stream: () =>
            forkJoin({
                python: this.customTools.getPythonCodeTools(),
                mcp: this.mcpTools.getMcpTools(),
                labels: this.labelsStore.loadLabels(),
            }).pipe(
                tap({
                    error: (err: unknown) => {
                        if (this.loaded() === null || wasHandledByForbiddenInterceptor(err)) return;
                        this.toast.error('Failed to reload the tools; the list shown may be out of date.');
                    },
                })
            ),
    });

    /**
     * The last good list, with the saves since then: a failed reload keeps it, and with it the open editor. Null until
     * the first load succeeds.
     */
    private readonly loaded = linkedSignal<LoadedTools | undefined, LoadedTools | null>({
        source: () => (this.data.hasValue() ? this.data.value() : undefined),
        computation: (tools, previous) => tools ?? previous?.value ?? null,
    });
    /** The first load only: a reload after a save keeps the tree on screen. */
    readonly loading = computed<boolean>(() => this.loaded() === null && this.data.isLoading());
    readonly failed = computed<boolean>(() => this.loaded() === null && this.data.status() === 'error');

    /**
     * Label lists written since the tools last loaded, by `toolKey`. The server replaces a tool's labels with the list
     * it is sent, so each change must build on the previous one even before the reload lands; a fresh load drops them.
     */
    private readonly labelOverrides = linkedSignal<LoadedTools | undefined, ReadonlyMap<string, number[]>>({
        source: () => (this.data.hasValue() ? this.data.value() : undefined),
        computation: (tools, previous) => (tools ? new Map() : (previous?.value ?? new Map())),
    });

    readonly tools = computed<ExplorerTool[]>(() => {
        const value = this.loaded();
        if (!value) return [];
        const python: ExplorerTool[] = value.python.map((tool) => ({
            kind: 'custom',
            id: tool.id,
            name: tool.name,
            description: tool.description,
            builtIn: tool.built_in,
            labelIds: this.labelOverrides().get(toolKey('custom', tool.id)) ?? tool.labels,
            builtInLabelIds: tool.built_in_labels,
            pythonTool: { ...tool, labels: this.labelOverrides().get(toolKey('custom', tool.id)) ?? tool.labels },
        }));
        const mcp: ExplorerTool[] = value.mcp.map((tool) => ({
            kind: 'mcp',
            id: tool.id,
            name: tool.name,
            description: '',
            builtIn: false,
            labelIds: this.labelOverrides().get(toolKey('mcp', tool.id)) ?? tool.labels,
            builtInLabelIds: [],
            mcpTool: { ...tool, labels: this.labelOverrides().get(toolKey('mcp', tool.id)) ?? tool.labels },
        }));
        return [...python, ...mcp].sort(
            (a, b) => toolOrderGroup(a) - toolOrderGroup(b) || a.name.localeCompare(b.name)
        );
    });

    /** The tools by `toolKey`, so lookups don't scan the list. */
    private readonly toolsByKey = computed<ReadonlyMap<string, ExplorerTool>>(
        () => new Map(this.tools().map((tool) => [toolKey(tool.kind, tool.id), tool]))
    );

    /** The tool label tree and the tools' labels: filter, picker, and optimistic label edits. */
    readonly labels = new LabelScope(this.labelsStore, {
        items: computed(() =>
            this.tools().map((tool) => ({
                key: toolKey(tool.kind, tool.id),
                labelIds: tool.labelIds,
                builtInLabelIds: tool.builtInLabelIds,
            }))
        ),
        setLocal: (labels) => this.labelOverrides.update((current) => new Map([...current, ...labels])),
        save: (key, labelIds) => {
            const tool = this.toolsByKey().get(key);
            if (!tool) return of(null);
            return tool.kind === 'mcp'
                ? this.mcpTools.patchMcpTool(tool.id, { labels: labelIds })
                : this.customTools.patchPythonCodeTool(tool.id, { labels: labelIds });
        },
        noun: { one: 'tool', many: 'tools' },
    });

    private readonly filteredTools = computed<ExplorerTool[]>(() => {
        const types = this.typeFilter();
        const query = this.pageStore.search().trim().toLowerCase();
        const tools = this.tools();
        const usage = this.usageByIndex();
        const filter: ToolsFilterState = {
            ...EMPTY_TOOLS_FILTER,
            usageBuckets: this.usageBuckets(),
            unusedOnly: this.unusedOnly(),
        };
        const context: ToolFilterContext = {
            filter,
            sidebarLabelFilter: 'all',
            labelById: new Map(),
            searchTerm: '',
            usage,
            applySourceFilter: false,
        };
        const indexOf = new Map(tools.map((tool, index) => [tool, index]));
        const adapter = this.filterAdapter(indexOf);
        const filtered = tools.filter(
            (tool) =>
                (types.length === 0 || types.includes(toolType(tool))) &&
                (!query || tool.name.toLowerCase().includes(query)) &&
                matchesToolFilter(tool, context, adapter)
        );
        const order = this.sortOrder();
        return order === 'default' ? filtered : [...filtered].sort((a, b) => compareTools(a, b, order, usage, adapter));
    });

    /**
     * Usage counts from the Tools page's bulk usage call, keyed by the tool's index in `tools` (Python and MCP ids
     * can collide). Loaded only while a Usage filter or a usage sort needs them.
     */
    private readonly usageByIndex = computed<Map<number, GetBulkToolUsageItem>>(() => {
        const usage = this.usage();
        const result = new Map<number, GetBulkToolUsageItem>();
        this.tools().forEach((tool, index) => {
            const item = usage.get(toolKey(tool.kind, tool.id));
            if (item) result.set(index, item);
        });
        return result;
    });

    readonly visibleToolCount = computed<number>(() => this.visibleToolKeys().length);

    /** Puts every tool now shown (after filters and search) in the multi-selection. */
    selectAllVisible(): void {
        this.multiSelection.selectAll(this.visibleToolKeys());
    }

    /** The tools now shown, for "Delete all unused" (which, as on the Tools page, works on the filtered list). */
    readonly visibleTools = computed<ExplorerTool[]>(() => {
        const byKey = this.toolsByKey();
        return this.visibleToolKeys()
            .map((key) => byKey.get(key))
            .filter((tool): tool is ExplorerTool => tool !== undefined);
    });

    /**
     * One row per tool (custom Python, built-in Python, MCP; by name within each). Ticked labels filter it: a tool
     * shows when it has any ticked label, built-in ones included (a ticked label also matches its child labels), or
     * has no labels at all while "Unlabeled" is ticked.
     */
    readonly tree = computed<BranchTreeNode[]>(() => {
        const matches = this.labels.matches();
        return this.filteredTools()
            .filter((tool) => matches([...tool.labelIds, ...tool.builtInLabelIds]))
            .map((tool) => this.toNode(tool));
    });

    /** The tool rows in the order shown, for Shift + click ranges. */
    private readonly visibleToolKeys = computed<string[]>(() =>
        this.tree().flatMap((node) => (node.kind === 'tool' ? [toolKey(node.toolKind, node.toolId)] : []))
    );

    readonly selectedTool = computed<SelectedExplorerTool | null>(() => {
        const selection = this.pageStore.selectedNode();
        if (selection.kind !== 'tool') return null;
        const tool = this.toolsByKey().get(toolKey(selection.toolKind, selection.id));
        if (!tool) return null;
        return { tool };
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
     * Opens an empty editor for a new tool. While labels are ticked in the Filter tools popover, the tool gets those
     * labels once it is created.
     */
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
    draftCreated(kind: ToolKind, created: GetPythonCodeToolRequest | GetMcpToolRequest, labelIds: number[]): void {
        this.putTool(kind, created);
        this.createdFromDraft.set({ kind, id: created.id, sequence: this.draftSequence() });
        this.catalogs.reloadLoadedCatalogs();
        this.pageStore.selectTool(kind, created.id);
        if (labelIds.length === 0) {
            this.data.reload();
            return;
        }
        this.setLabelOverride(kind, created.id, labelIds);
        const patch$: Observable<unknown> =
            kind === 'mcp'
                ? this.mcpTools.patchMcpTool(created.id, { labels: labelIds })
                : this.customTools.patchPythonCodeTool(created.id, { labels: labelIds });
        patch$.subscribe({
            next: () => this.data.reload(),
            error: (err: unknown) => {
                this.toast.error(extractServerMessage(err) ?? `Failed to add the label to "${created.name}".`);
                this.data.reload();
            },
        });
    }

    constructor() {
        // Usage, as the Tools page loads it: once a Usage filter or usage sort needs it, and again after a reload.
        effect((onCleanup) => {
            if (!this.needsUsage()) return;
            const tools = this.tools();
            const ids = (kind: ToolKind) => tools.filter((tool) => tool.kind === kind).map((tool) => tool.id);
            const load = (kind: ToolKind, port: CustomToolsPort | McpToolsPort) => {
                const kindIds = ids(kind);
                return kindIds.length
                    ? port.getBulkUsage(kindIds).pipe(map((items) => items.map((item) => [kind, item] as const)))
                    : of([]);
            };
            const subscription = forkJoin([load('custom', this.customPort), load('mcp', this.mcpPort)]).subscribe({
                next: ([custom, mcp]) =>
                    this.usage.set(new Map([...custom, ...mcp].map(([kind, item]) => [toolKey(kind, item.id), item]))),
                error: (err: unknown) => this.toast.error(extractServerMessage(err) ?? 'Failed to load tool usage.'),
            });
            onCleanup(() => subscription.unsubscribe());
        });
    }

    /** Starts the first load; later calls do nothing. */
    load(): void {
        this.requested.set(true);
    }

    reload(): void {
        this.data.reload();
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

    /** After a save: the tool is shown as the server stored it at once, so reopening it never shows the old one. */
    toolSaved(kind: ToolKind, tool: GetPythonCodeToolRequest | GetMcpToolRequest): void {
        this.putTool(kind, tool);
        this.afterToolChanged();
    }

    private putTool(kind: ToolKind, tool: GetPythonCodeToolRequest | GetMcpToolRequest): void {
        const put = <T extends { id: number }>(list: T[], saved: T): T[] =>
            list.some((item) => item.id === saved.id)
                ? list.map((item) => (item.id === saved.id ? saved : item))
                : [...list, saved];
        this.loaded.update((current) => {
            if (!current) return current;
            return kind === 'mcp'
                ? { ...current, mcp: put(current.mcp, tool as GetMcpToolRequest) }
                : { ...current, python: put(current.python, tool as GetPythonCodeToolRequest) };
        });
    }

    /**
     * After a save or an import: reload, so the tree shows names and labels, and so do the surface cards' tool
     * catalogs (a tool's required settings live there).
     */
    afterToolChanged(): void {
        this.data.reload();
        this.catalogs.reloadLoadedCatalogs();
    }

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

    /** Adds the tools now shown to the ticked ones; with all of them ticked, unticks everything. */
    toggleTickAll(): void {
        if (this.allVisibleTicked()) this.exportTicks.clear();
        else this.exportTicks.selectAll([...this.exportTicks.keys(), ...this.visibleExportKeys()]);
    }

    /** What dragging this tool drags: the selected tools shown when the tool is in it, else the tool alone. */
    dragSetFor(kind: ToolKind, id: number): DraggedTool[] {
        const tool = this.findTool(kind, id);
        const tools = this.isMultiSelected(kind, id) ? this.selectedTools() : tool ? [tool] : [];
        return tools.map(({ kind, id, name, description, builtIn }) => ({ kind, id, name, description, builtIn }));
    }

    /** After a copy or a create: reload and select the new tool. */
    showNewTool(kind: ToolKind, created: { id: number }): void {
        this.pageStore.selectTool(kind, created.id);
        this.data.reload();
        this.catalogs.reloadLoadedCatalogs();
    }

    /** After tools were moved to the recycle bin: they leave the selection, and the pane if it showed one. */
    afterToolsDeleted(tools: { kind: ToolKind; id: number }[]): void {
        this.multiSelection.remove(tools.map((tool) => toolKey(tool.kind, tool.id)));
        const selection = this.pageStore.selectedNode();
        if (
            selection.kind === 'tool' &&
            tools.some((tool) => tool.kind === selection.toolKind && tool.id === selection.id)
        ) {
            this.pageStore.clearSelection();
        }
        this.data.reload();
        this.catalogs.reloadLoadedCatalogs();
    }

    /** The Tools page's filter and sort adapter for these tools; ids are list indexes (see `usageByIndex`). */
    private filterAdapter(indexOf: ReadonlyMap<ExplorerTool, number>): ToolFilterAdapter<ExplorerTool> {
        return {
            idOf: (tool) => indexOf.get(tool) ?? -1,
            nameOf: (tool) => tool.name,
            labelIdsOf: (tool) => [...tool.labelIds, ...tool.builtInLabelIds],
            searchableTextOf: (tool) => [tool.name],
            updatedAtOf: (tool) => (tool.pythonTool ?? tool.mcpTool)?.updated_at,
            builtInOf: (tool) => tool.builtIn,
        };
    }

    /** Looks a tool up by kind and id (the server's copy is in `pythonTool` / `mcpTool`). */
    findTool(kind: ToolKind, id: number): ExplorerTool | null {
        return this.toolsByKey().get(toolKey(kind, id)) ?? null;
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
}
