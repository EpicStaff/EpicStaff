import { HttpRequest, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetPythonCodeToolRequest, LabelDto } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { ToastService } from '../../../services/notifications';
import { ToolListRow } from '../../tools/models/tool-list.model';
import { CustomToolsPort } from '../../tools/services/ports/custom-tools.port';
import { McpToolsPort } from '../../tools/services/ports/mcp-tools.port';
import { page } from '../../tools/utils/builtin-tool-labels.testing';
import { AgentsPageStore } from './agents-page-store.service';
import { ExplorerToolsStore } from './explorer-tools-store.service';
import { SurfaceCatalogsStore } from './surface-catalogs-store.service';

export const TOOL_LIST_PATH = '/api/tool-list/';

/** A tool list row as the server sends it; a copy is allowed (`copy_blocked_reason: null`) unless `fields` say otherwise. */
export function toolRow(
    kind: 'custom' | 'mcp',
    id: number,
    name: string,
    fields: Partial<Omit<ToolListRow, 'kind' | 'id' | 'name'>> = {}
): ToolListRow {
    return {
        kind,
        id,
        name,
        description: '',
        built_in: false,
        labels: [],
        built_in_labels: [],
        uses_secrets: false,
        updated_at: '2026-12-01T10:00:00Z',
        usage: { agent_surface: 0, shared_surface: 0, inline_surface: 0 },
        setting_variables: [],
        copy_blocked_reason: null,
        ...fields,
    };
}

/** Python tools (as `GET /api/python-code-tool/` returns them) as the tool list's rows, labels included. */
export function pythonToolRows(tools: GetPythonCodeToolRequest[]): ToolListRow[] {
    return tools.map((tool) =>
        toolRow('custom', tool.id, tool.name, {
            description: tool.description,
            built_in: tool.built_in,
            labels: tool.labels,
            built_in_labels: tool.built_in_labels,
        })
    );
}

/** `count` rows named "Tool <id>", custom Python tools with ids from `firstId`. */
export function customRows(count: number, firstId = 1): ToolListRow[] {
    return Array.from({ length: count }, (_, index) => toolRow('custom', firstId + index, `Tool ${firstId + index}`));
}

/** A `GET /api/tool-list/` answer. */
export function toolListPage(rows: ToolListRow[], options: { count?: number; next?: string | null } = {}) {
    return {
        count: options.count ?? rows.length,
        next: options.next ?? null,
        previous: null,
        results: rows,
        has_tools: rows.length > 0,
        has_exportable_tools: rows.some((row) => !row.built_in),
    };
}

/** The query of a request, whether the client built it with `HttpParams` or requested a `next` URL as is. */
export function queryOf(request: HttpRequest<unknown>): URLSearchParams {
    return new URL(request.urlWithParams, 'http://localhost').searchParams;
}

export function isToolListRequest(request: HttpRequest<unknown>): boolean {
    return (
        request.method === 'GET' && new URL(request.urlWithParams, 'http://localhost').pathname.endsWith(TOOL_LIST_PATH)
    );
}

/** The offset a tool list request asks for; none sent is the first page. */
export function offsetOf(request: HttpRequest<unknown>): number {
    return Number(queryOf(request).get('offset') ?? 0);
}

export interface ToolsStoreHarness {
    store: ExplorerToolsStore;
    pageStore: AgentsPageStore;
    backend: HttpTestingController;
    toast: {
        success: ReturnType<typeof vi.fn>;
        error: ReturnType<typeof vi.fn>;
        warning: ReturnType<typeof vi.fn>;
        info: ReturnType<typeof vi.fn>;
    };
}

/**
 * The real Agents page tools store against a fake backend; nothing loaded yet. Configures the TestBed: add more
 * providers with `providers`.
 */
export function toolsStoreHarness(providers: unknown[] = []): ToolsStoreHarness {
    const toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() };
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            { provide: ToastService, useValue: toast },
            AgentsPageStore,
            SurfaceCatalogsStore,
            ExplorerToolsStore,
            CustomToolsPort,
            McpToolsPort,
            ...(providers as never[]),
        ],
    });
    return {
        store: TestBed.inject(ExplorerToolsStore),
        pageStore: TestBed.inject(AgentsPageStore),
        backend: TestBed.inject(HttpTestingController),
        toast,
    };
}

/** Lets signals, effects and resources run. */
export async function settle(): Promise<void> {
    for (let round = 0; round < 3; round++) {
        TestBed.tick();
        await Promise.resolve();
    }
}

/** Answers the Tool labels request(s) the store makes. */
export function answerLabels(backend: HttpTestingController, labels: LabelDto[]): void {
    backend
        .match((request) => request.method === 'GET' && request.url === '/api/tool-labels/')
        .forEach((request) => request.flush(page(labels)));
}

/** The Tools section's first page, loaded with `rows` (and `count` and `next` as given). */
export async function loadedToolsStore(
    rows: ToolListRow[],
    labels: LabelDto[],
    pageOptions: { count?: number; next?: string | null } = {},
    providers: unknown[] = []
): Promise<ToolsStoreHarness> {
    const harness = toolsStoreHarness(providers);
    harness.store.load();
    await settle();
    // The list may wait out the search debounce even on its first load.
    if (vi.isFakeTimers()) vi.advanceTimersByTime(250);
    await settle();
    answerLabels(harness.backend, labels);
    harness.backend.expectOne(isToolListRequest).flush(toolListPage(rows, pageOptions));
    await settle();
    return harness;
}
