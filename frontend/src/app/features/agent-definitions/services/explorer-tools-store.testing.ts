import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetPythonCodeToolRequest, LabelDto } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { CustomToolsPort } from '../../tools/pages/tools-list-page/components/tools-list/custom-tools.port';
import { McpToolsPort } from '../../tools/pages/tools-list-page/components/tools-list/mcp-tools.port';
import { page } from '../../tools/utils/builtin-tool-labels.testing';
import { AgentsPageStore } from './agents-page-store.service';
import { ExplorerToolsStore } from './explorer-tools-store.service';
import { SurfaceCatalogsStore } from './surface-catalogs-store.service';

const isGet = (url: string) => (request: { method: string; url: string }) =>
    request.method === 'GET' && request.url === url;

/**
 * The real Agents page tools store, loaded from a fake backend that answers the Python tools, no MCP tools and the
 * Tool labels. Configures the TestBed: add more providers with `providers`.
 */
export async function loadedToolsStore(
    python: GetPythonCodeToolRequest[],
    labels: LabelDto[],
    providers: unknown[] = []
): Promise<ExplorerToolsStore> {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            AgentsPageStore,
            SurfaceCatalogsStore,
            ExplorerToolsStore,
            CustomToolsPort,
            McpToolsPort,
            ...(providers as never[]),
        ],
    });
    const backend = TestBed.inject(HttpTestingController);
    const store = TestBed.inject(ExplorerToolsStore);
    store.load();
    TestBed.tick();
    (await vi.waitFor(() => backend.expectOne(isGet('/api/python-code-tool/')))).flush(page(python));
    backend.expectOne(isGet('/api/mcp-tools/')).flush(page([]));
    backend.match(isGet('/api/tool-labels/')).forEach((request) => request.flush(page(labels)));
    await vi.waitFor(() => {
        TestBed.tick();
        expect(store.tools()).toHaveLength(python.length);
    });
    return store;
}
