import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActionCode, OwnRuleSummary, RoleFileEntityPermissionRow } from '@shared/models';
import { firstValueFrom, Observable } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { RoleEntityPermissionsApiService } from './role-entity-permissions-api.service';

const LIST_URL = '/api/admin/roles/5/entity-permissions/';

const FOLDER_ROW: RoleFileEntityPermissionRow = {
    entity_id: 31,
    name: 'hr',
    actions: [ActionCode.Read],
    source: 'own',
    editable_actions: [ActionCode.Create, ActionCode.Read],
    path: 'hr/',
    item_type: 'folder',
    inherited_from: null,
    items_inside_differ: true,
    own_rules_inside: 2,
};

const FILES_SUMMARY: OwnRuleSummary = {
    rules: 1,
    rules_with_action: { [ActionCode.Read]: 1 },
    rules_without_action: { [ActionCode.Create]: 1, [ActionCode.Update]: 1 },
    has_items_without_rule: true,
};

interface FileRowsBody {
    results: RoleFileEntityPermissionRow[];
    own_rule_summary: OwnRuleSummary;
    more_matches: boolean;
}

/** `listFiles` takes a folder or a search, never both. */
interface FilesApi {
    listFiles(
        roleId: number,
        query: { parentPath: string } | { search: string },
        orgId?: number
    ): Observable<FileRowsBody>;
}

describe('RoleEntityPermissionsApiService', () => {
    let service: RoleEntityPermissionsApiService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        service = TestBed.inject(RoleEntityPermissionsApiService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    // Through the interface above, the spec compiles whichever signature `listFiles` has.
    const filesApi = (): FilesApi => service as unknown as FilesApi;

    it('lists a kind with only the kind when no option is given', () => {
        service.listEntities(5, 'flow').subscribe();

        const request = httpMock.expectOne((candidate) => candidate.url === LIST_URL);
        expect(request.request.method).toBe('GET');
        expect(request.request.params.keys()).toEqual(['entity_kind']);
        expect(request.request.params.get('entity_kind')).toBe('flow');
        request.flush({ count: 0, next: null, previous: null, results: [] });
    });

    it('sends the search, page, page size and organization of a built-in role', () => {
        service.listEntities(5, 'secret', { search: 'api', page: 2, pageSize: 200, orgId: 9 }).subscribe();

        const request = httpMock.expectOne((candidate) => candidate.url === LIST_URL);
        const params = request.request.params;
        expect([
            params.get('entity_kind'),
            params.get('search'),
            params.get('page'),
            params.get('page_size'),
            params.get('org_id'),
        ]).toEqual(['secret', 'api', '2', '200', '9']);
        request.flush({ count: 0, next: null, previous: null, results: [] });
    });

    it('lists the root folder of the file tree and answers its rows with the summary of all files', async () => {
        const answer = firstValueFrom(filesApi().listFiles(5, { parentPath: '' }));

        const request = httpMock.expectOne((candidate) => candidate.url === `${LIST_URL}files/`);
        expect(request.request.method).toBe('GET');
        expect(request.request.params.keys()).toEqual(['parent_path']);
        expect(request.request.params.get('parent_path')).toBe('');
        const body = { results: [FOLDER_ROW], own_rule_summary: FILES_SUMMARY, more_matches: false };
        request.flush(body);
        expect(await answer).toEqual(body);
    });

    it('lists a folder of a built-in role in the given organization', () => {
        filesApi().listFiles(5, { parentPath: 'hr/' }, 9).subscribe();

        const request = httpMock.expectOne((candidate) => candidate.url === `${LIST_URL}files/`);
        expect(request.request.params.get('parent_path')).toBe('hr/');
        expect(request.request.params.get('org_id')).toBe('9');
        request.flush({ results: [] });
    });

    it('searches every file and folder without a parent path, and answers the matches with more_matches', async () => {
        const answer = firstValueFrom(filesApi().listFiles(5, { search: 'plan' }));

        const request = httpMock.expectOne((candidate) => candidate.url === `${LIST_URL}files/`);
        expect(request.request.method).toBe('GET');
        expect(request.request.params.keys()).toEqual(['search']);
        expect(request.request.params.get('search')).toBe('plan');
        const body = { results: [FOLDER_ROW], own_rule_summary: FILES_SUMMARY, more_matches: true };
        request.flush(body);
        expect(await answer).toEqual(body);
    });
});
