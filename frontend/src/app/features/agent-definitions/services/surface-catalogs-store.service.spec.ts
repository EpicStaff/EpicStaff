import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { forkJoin } from 'rxjs';

import { ConfigService } from '../../../services/config';
import {
    customRows,
    isToolListRequest,
    offsetOf,
    queryOf,
    toolListPage,
    toolRow,
} from './explorer-tools-store.testing';
import { SurfaceCatalogsStore } from './surface-catalogs-store.service';

describe('SurfaceCatalogsStore tool catalogs', () => {
    let store: SurfaceCatalogsStore;
    let backend: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                SurfaceCatalogsStore,
            ],
        });
        store = TestBed.inject(SurfaceCatalogsStore);
        backend = TestBed.inject(HttpTestingController);
    });

    it('fills the Python and MCP pickers from one slim tool list request', () => {
        forkJoin([store.loadPythonTools(), store.loadMcpTools()]).subscribe();

        const requests = backend.match(isToolListRequest);
        expect(requests).toHaveLength(1);
        expect(queryOf(requests[0].request).get('limit')).toBe('1000');
        backend.expectNone(
            (request) => request.url.endsWith('/python-code-tool/') || request.url.endsWith('/mcp-tools/')
        );
        requests[0].flush(
            toolListPage([
                toolRow('custom', 3, 'Weather', {
                    description: 'Reads the forecast',
                    setting_variables: [
                        {
                            name: 'api_key',
                            type: 'string',
                            description: 'Key',
                            input_type: 'user_input',
                            required: true,
                            default_value: null,
                        },
                        {
                            name: 'units',
                            type: 'string',
                            description: '',
                            input_type: 'mixed',
                            required: false,
                            default_value: 'metric',
                        },
                    ],
                }),
                toolRow('mcp', 3, 'Search'),
                toolRow('custom', 5, 'File Info Tool', { built_in: true }),
            ])
        );

        expect(store.pythonTools()).toEqual([
            {
                id: 3,
                name: 'Weather',
                description: 'Reads the forecast',
                kind: 'python',
                built_in: false,
                settingVariables: [
                    { name: 'api_key', type: 'string', description: 'Key', inputType: 'user_input', mustBeSet: true },
                    { name: 'units', type: 'string', description: '', inputType: 'mixed', mustBeSet: false },
                ],
            },
            { id: 5, name: 'File Info Tool', description: '', kind: 'python', built_in: true, settingVariables: [] },
        ]);
        expect(store.mcpTools()).toEqual([expect.objectContaining({ id: 3, name: 'Search', kind: 'mcp' })]);
    });

    it('asks again once a reload of the loaded catalogs is requested', () => {
        store.loadPythonTools().subscribe();
        backend.expectOne(isToolListRequest).flush(toolListPage([toolRow('custom', 3, 'Weather')]));

        store.reloadLoadedCatalogs();

        backend.expectOne(isToolListRequest).flush(toolListPage([toolRow('custom', 3, 'Weather v2')]));
        expect(store.pythonTools().map((tool) => tool.name)).toEqual(['Weather v2']);
    });

    it('pages through the tool list until the server has no next page', () => {
        store.loadPythonTools().subscribe();

        backend
            .expectOne(isToolListRequest)
            .flush(toolListPage(customRows(1000), { count: 1500, next: '/api/tool-list/?limit=1000&offset=1000' }));
        const second = backend.expectOne(isToolListRequest);
        expect(offsetOf(second.request)).toBe(1000);
        second.flush(toolListPage(customRows(500, 1001), { count: 1500 }));

        backend.expectNone(isToolListRequest);
        expect(store.pythonTools()).toHaveLength(1500);
        expect(store.pythonTools()[1499].id).toBe(1500);
    });

    it('reloads both catalogs with one request when both are asked for together', () => {
        store.reloadPythonTools().subscribe();
        store.reloadMcpTools().subscribe();

        expect(backend.match(isToolListRequest)).toHaveLength(1);
    });
});
