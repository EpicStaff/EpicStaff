import { GetMcpToolRequest, GetPythonCodeToolRequest } from '@shared/models';

import {
    ALPHA,
    pythonTool,
    STORAGE,
    STORAGE_READ,
    TOOL_LABELS,
    ZETA,
} from '../../tools/utils/builtin-tool-labels.testing';
import {
    answerLabels,
    customRows,
    isToolListRequest,
    loadedToolsStore,
    offsetOf,
    queryOf,
    settle,
    toolListPage,
    toolRow,
    ToolsStoreHarness,
    toolsStoreHarness,
} from './explorer-tools-store.testing';
import { UNLABELED_FILTER_VALUE } from './label-scope';

const SEARCH_DEBOUNCE_MS = 250;
const PAGE_SIZE = 50;

/** Lets a debounced change through, then signals and resources run. */
async function settleDebounced(): Promise<void> {
    vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS);
    await settle();
}

function names(harness: ToolsStoreHarness): string[] {
    return harness.store.tree().flatMap((node) => (node.kind === 'tool' ? [node.label] : []));
}

/** The first page of 50 custom tools, with a next page. */
function storeWithFullFirstPage(): Promise<ToolsStoreHarness> {
    return loadedToolsStore(customRows(PAGE_SIZE), TOOL_LABELS, {
        count: 60,
        next: '/api/tool-list/?limit=50&offset=50',
    });
}

describe('ExplorerToolsStore paged tool list', () => {
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
    afterEach(() => vi.useRealTimers());

    it('loads the first 50 tools and shows them in the order the server sent', async () => {
        const harness = toolsStoreHarness();
        harness.store.load();
        await settleDebounced();
        answerLabels(harness.backend, TOOL_LABELS);

        const request = harness.backend.expectOne(isToolListRequest);
        request.flush(toolListPage([toolRow('mcp', 3, 'Zulu'), toolRow('custom', 3, 'Alpha')]));
        await settle();

        expect(queryOf(request.request).get('limit')).toBe(String(PAGE_SIZE));
        expect(offsetOf(request.request)).toBe(0);
        expect(names(harness)).toEqual(['Zulu', 'Alpha']);
    });

    it.each<[string, (harness: ToolsStoreHarness) => void, Record<string, string>]>([
        [
            'type, usage buckets, labels and sort',
            ({ store }) => {
                store.typeFilter.set(['custom', 'mcp']);
                store.usageBuckets.set(['agent_surface', 'inline_surface']);
                store.labels.filter.set([String(STORAGE), String(ALPHA)]);
                store.sortOrder.set('name_desc');
            },
            {
                type: 'custom,mcp',
                usage: 'agent_surface,inline_surface',
                labels: `${STORAGE},${ALPHA}`,
                sort: 'name_desc',
            },
        ],
        ['"Not Used"', ({ store }) => store.unusedOnly.set(true), { usage: 'unused' }],
        ['"Unlabeled"', ({ store }) => store.labels.filter.set([UNLABELED_FILTER_VALUE]), { unlabeled: 'true' }],
        ['the search', ({ pageStore }) => pageStore.setSearch('web'), { search: 'web' }],
    ])('sends %s as query parameters and starts again from the first page', async (_case, change, expected) => {
        const harness = await storeWithFullFirstPage();

        change(harness);
        await settleDebounced();

        const requests = harness.backend.match(isToolListRequest);
        const latest = requests[requests.length - 1];
        const query = queryOf(latest.request);
        for (const [name, value] of Object.entries(expected)) expect(query.get(name)).toBe(value);
        expect(query.get('limit')).toBe(String(PAGE_SIZE));
        expect(offsetOf(latest.request)).toBe(0);
        latest.flush(toolListPage([toolRow('custom', 900, 'Only match')]));
        await settle();
        expect(names(harness)).toEqual(['Only match']);
    });

    it('waits 250 ms after the last keystroke before searching', async () => {
        const harness = await storeWithFullFirstPage();

        harness.pageStore.setSearch('w');
        await settle();
        vi.advanceTimersByTime(100);
        harness.pageStore.setSearch('web');
        await settle();
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS - 1);
        await settle();

        expect(harness.backend.match(isToolListRequest)).toEqual([]);

        vi.advanceTimersByTime(1);
        await settle();

        const requests = harness.backend.match(isToolListRequest);
        expect(requests.map((request) => queryOf(request.request).get('search'))).toEqual(['web']);
    });

    it('loads the next page after the rows already shown and appends it, each tool once', async () => {
        const harness = await storeWithFullFirstPage();

        harness.store.loadMore();
        await settle();

        const request = harness.backend.expectOne(isToolListRequest);
        expect(offsetOf(request.request)).toBe(PAGE_SIZE);
        expect(queryOf(request.request).get('limit')).toBe(String(PAGE_SIZE));
        // A tool saved meanwhile moved into the next page: it is shown once. An MCP tool may share a Python tool's id.
        request.flush(
            toolListPage([toolRow('custom', PAGE_SIZE, `Tool ${PAGE_SIZE}`), toolRow('mcp', PAGE_SIZE, 'Mcp tool')], {
                count: 60,
            })
        );
        await settle();

        const shown = names(harness);
        expect(shown).toHaveLength(PAGE_SIZE + 1);
        expect(shown.slice(-2)).toEqual([`Tool ${PAGE_SIZE}`, 'Mcp tool']);
    });

    it.each([
        ['a tool after a save', ({ store }: ToolsStoreHarness) => store.toolSaved('custom', pythonTool(3, 'Tool 3'))],
        [
            'tools after a delete',
            ({ store }: ToolsStoreHarness) => store.afterToolsDeleted([{ kind: 'custom', id: 3 }]),
        ],
    ])('reloads from the first page for %s', async (_case, change) => {
        const harness = await storeWithFullFirstPage();
        harness.store.loadMore();
        await settle();
        harness.backend.expectOne(isToolListRequest).flush(toolListPage(customRows(10, 51), { count: 60 }));
        await settle();

        change(harness);
        await settleDebounced();

        const requests = harness.backend.match(isToolListRequest);
        expect(requests.length).toBeGreaterThan(0);
        expect(requests.map((request) => offsetOf(request.request))).toEqual(requests.map(() => 0));
    });
});

describe('ExplorerToolsStore selected tool', () => {
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
    afterEach(() => vi.useRealTimers());

    const FULL_PYTHON_TOOL = {
        ...pythonTool(7, 'Listed tool'),
        python_code: { code: 'def main():\n    return 1\n', entrypoint: 'main', libraries: [] },
        variables: [{ name: 'token', input_type: 'user_input' }],
    } as unknown as GetPythonCodeToolRequest;
    const FULL_MCP_TOOL = {
        id: 400,
        name: 'Linked MCP tool',
        transport: 'https://mcp.example.com/sse',
        tool_name: 'search',
        labels: [],
    } as unknown as GetMcpToolRequest;

    it.each([
        {
            how: 'picked from the list',
            kind: 'custom' as const,
            id: 7,
            url: '/api/python-code-tool/7/',
            full: FULL_PYTHON_TOOL,
            paneTool: (harness: ToolsStoreHarness) => harness.store.selectedTool()?.tool.pythonTool,
        },
        {
            how: 'opened from a link while not among the loaded rows',
            kind: 'mcp' as const,
            id: 400,
            url: '/api/mcp-tools/400/',
            full: FULL_MCP_TOOL,
            paneTool: (harness: ToolsStoreHarness) => harness.store.selectedTool()?.tool.mcpTool,
        },
    ])('a tool $how is fetched by id and the pane gets all of it', async ({ kind, id, url, full, paneTool }) => {
        const harness = await loadedToolsStore([toolRow('custom', 7, 'Listed tool')], TOOL_LABELS);

        harness.pageStore.selectTool(kind, id);
        await settle();
        harness.backend.expectOne({ method: 'GET', url }).flush(full);
        await settle();

        expect(paneTool(harness)).toEqual(expect.objectContaining(full));
    });
});

describe('ExplorerToolsStore select all', () => {
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
    afterEach(() => vi.useRealTimers());

    it('selects every tool the current filters match, also those not loaded yet', async () => {
        const harness = await storeWithFullFirstPage();
        harness.store.typeFilter.set(['custom']);
        await settleDebounced();
        harness.backend
            .match(isToolListRequest)
            .forEach((request) =>
                request.flush(
                    toolListPage(customRows(PAGE_SIZE), { count: 60, next: '/api/tool-list/?limit=50&offset=50' })
                )
            );
        await settle();

        harness.store.selectAllVisible();
        await settle();

        const request = harness.backend.expectOne(isToolListRequest);
        expect(queryOf(request.request).get('limit')).toBe('1000');
        expect(queryOf(request.request).get('type')).toBe('custom');
        request.flush(toolListPage(customRows(60)));
        await settle();
        expect(harness.store.isMultiSelected('custom', 1)).toBe(true);
        expect(harness.store.isMultiSelected('custom', 60)).toBe(true);
        expect(harness.toast.warning).not.toHaveBeenCalled();
        expect(harness.toast.error).not.toHaveBeenCalled();
    });

    it('says so when more than 1000 tools match', async () => {
        const harness = await storeWithFullFirstPage();

        harness.store.selectAllVisible();
        await settle();
        harness.backend.expectOne(isToolListRequest).flush(toolListPage(customRows(1000), { count: 1500 }));
        await settle();

        const toasts = [harness.toast.warning, harness.toast.info, harness.toast.error].flatMap(
            (spy) => spy.mock.calls
        );
        expect(toasts).toHaveLength(1);
    });
});

describe('ExplorerToolsStore new tool while the label filter is on', () => {
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
    afterEach(() => vi.useRealTimers());

    it('gives the new tool only the ticked organization labels, never a built-in one', async () => {
        const { store, backend } = await loadedToolsStore(customRows(3), TOOL_LABELS);
        store.labels.filter.set([String(STORAGE_READ), String(ZETA)]);
        await settleDebounced();

        store.beginCreateTool('custom');
        store.draftCreated('custom', pythonTool(9, 'New Tool'), store.draftTool()?.labelIds ?? []);

        const patch = backend.expectOne(
            (request) => request.method === 'PATCH' && request.url === '/api/python-code-tool/9/'
        );
        expect(patch.request.body.labels).toEqual([ZETA]);
    });
});

describe('ExplorerToolsStore label edits across a reload', () => {
    // The label save waits for a quiet time (an RxJS timer, so every timer is faked).
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    const LABEL_SAVE_QUIET_MS = 300;

    /** Adds `labelId` to the tool and answers its PATCH; returns the labels the PATCH sent. */
    async function addLabel(harness: ToolsStoreHarness, kind: 'custom', id: number, labelId: number) {
        harness.store.labels.setLabel([`${kind}:${id}`], labelId, true);
        vi.advanceTimersByTime(LABEL_SAVE_QUIET_MS);
        await settle();
        const patch = harness.backend.expectOne(
            (request) => request.method === 'PATCH' && request.url === `/api/python-code-tool/${id}/`
        );
        const sent = patch.request.body.labels as number[];
        patch.flush(pythonTool(id, `Tool ${id}`, { labels: sent }));
        await settle();
        return sent;
    }

    it('keeps the first label when the open tool leaves the first page and gets a second one', async () => {
        const harness = await loadedToolsStore([toolRow('custom', 7, 'Listed tool')], TOOL_LABELS);
        harness.pageStore.selectTool('custom', 7);
        await settle();
        harness.backend.expectOne('/api/python-code-tool/7/').flush(pythonTool(7, 'Listed tool'));
        await settle();

        expect(await addLabel(harness, 'custom', 7, ALPHA)).toEqual([ALPHA]);
        harness.pageStore.setSearch('other');
        await settleDebounced();
        harness.backend.expectOne(isToolListRequest).flush(toolListPage([toolRow('custom', 8, 'Other tool')]));
        await settle();

        expect(await addLabel(harness, 'custom', 7, ZETA)).toEqual([ALPHA, ZETA]);
        expect(harness.store.selectedTool()?.tool.labelIds).toEqual([ALPHA, ZETA]);
    });

    it('keeps the first label of a tool that only "Select all" brought in, across a reload', async () => {
        const harness = await storeWithFullFirstPage();
        harness.store.selectAllVisible();
        await settle();
        harness.backend.expectOne(isToolListRequest).flush(toolListPage(customRows(60)));
        await settle();

        expect(await addLabel(harness, 'custom', 55, ALPHA)).toEqual([ALPHA]);
        harness.store.reload();
        await settle();
        harness.backend
            .expectOne(isToolListRequest)
            .flush(toolListPage(customRows(PAGE_SIZE), { count: 60, next: '/api/tool-list/?limit=50&offset=50' }));
        await settle();

        expect(await addLabel(harness, 'custom', 55, ZETA)).toEqual([ALPHA, ZETA]);
    });
});

describe('ExplorerToolsStore select all answered after a filter change', () => {
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
    afterEach(() => vi.useRealTimers());

    const isSelectAll = (request: Parameters<typeof isToolListRequest>[0]) =>
        isToolListRequest(request) && queryOf(request).get('limit') === '1000';

    it.each([
        {
            what: '"Select all"',
            start: ({ store }: ToolsStoreHarness) => store.selectAllVisible(),
            picked: ({ store }: ToolsStoreHarness) => store.isMultiSelected('custom', 1),
        },
        {
            what: '"Select all" in export',
            start: ({ store }: ToolsStoreHarness) => {
                store.startExport();
                store.toggleTickAll();
            },
            picked: ({ store }: ToolsStoreHarness) => store.exportTicks.has('custom:1'),
        },
    ])('$what picks nothing for the filters it no longer matches', async ({ start, picked }) => {
        const harness = await storeWithFullFirstPage();
        start(harness);
        await settle();
        const selectAll = harness.backend.expectOne(isSelectAll);

        harness.store.typeFilter.set(['mcp']);
        await settleDebounced();
        harness.backend.expectOne(isToolListRequest).flush(toolListPage([toolRow('mcp', 1, 'Mcp tool')]));
        await settle();
        selectAll.flush(toolListPage(customRows(60)));
        await settle();

        expect(picked(harness)).toBe(false);
    });
});

describe('ExplorerToolsStore open tool and autosave', () => {
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
    afterEach(() => vi.useRealTimers());

    it('keeps the saved version when the fetch of the open tool answers after the save', async () => {
        const harness = await loadedToolsStore([toolRow('custom', 7, 'Old name')], TOOL_LABELS);
        harness.pageStore.selectTool('custom', 7);
        await settle();
        const fetch = harness.backend.expectOne('/api/python-code-tool/7/');

        harness.store.toolSaved('custom', pythonTool(7, 'Saved name'));
        await settle();
        fetch.flush(pythonTool(7, 'Old name'));
        await settle();

        expect(harness.store.selectedTool()?.tool.name).toBe('Saved name');
    });
});

describe('ExplorerToolsStore query changed and changed back', () => {
    beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }));
    afterEach(() => vi.useRealTimers());

    it('sends no request and keeps the selection when the search returns to its value within 250 ms', async () => {
        const harness = await storeWithFullFirstPage();
        harness.store.toggleMultiSelected('custom', 1);

        harness.pageStore.setSearch('web');
        await settle();
        vi.advanceTimersByTime(100);
        harness.pageStore.setSearch('');
        await settleDebounced();

        expect(harness.backend.match(isToolListRequest)).toEqual([]);
        expect(harness.store.isMultiSelected('custom', 1)).toBe(true);
    });
});
