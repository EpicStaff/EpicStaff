import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActionCode, EntityKind, EntityRoleAccessRow } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../services/config';
import { EntityRoleAccessApiService } from './entity-role-access-api.service';

const ROWS: EntityRoleAccessRow[] = [
    {
        role_id: 3,
        role_name: 'Support',
        is_built_in: false,
        actions: [ActionCode.Read],
        source: 'inherited',
        inherited_from: 'hr/',
    },
];

describe('EntityRoleAccessApiService.getRoleAccess', () => {
    let service: EntityRoleAccessApiService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        service = TestBed.inject(EntityRoleAccessApiService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it.each<[Exclude<EntityKind, 'file'>, string]>([
        ['flow', '/api/graphs/7/role-access/'],
        ['agent', '/api/agent-definitions/7/role-access/'],
        ['python_tool', '/api/python-code-tool/7/role-access/'],
        ['mcp_tool', '/api/mcp-tools/7/role-access/'],
        ['knowledge_source', '/api/source-collections/7/role-access/'],
        ['secret', '/api/secrets/7/role-access/'],
    ])('asks the %s endpoint about the item by id', async (kind, url) => {
        const rows = firstValueFrom(service.getRoleAccess(kind, 7));

        const request = httpMock.expectOne(url);
        expect(request.request.method).toBe('GET');
        request.flush(ROWS);
        expect(await rows).toEqual(ROWS);
    });

    it('asks storage about a file by its path', async () => {
        const rows = firstValueFrom(service.getRoleAccess('file', 'hr/plan & notes.csv'));

        const request = httpMock.expectOne((candidate) => candidate.url === '/api/storage/role-access/');
        expect(request.request.method).toBe('GET');
        expect(request.request.params.get('path')).toBe('hr/plan & notes.csv');
        request.flush(ROWS);
        expect(await rows).toEqual(ROWS);
    });
});
