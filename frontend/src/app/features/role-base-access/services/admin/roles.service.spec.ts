import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { ActionCode, DuplicateRoleResponse, GetRoleResponse, UpdateRoleRequest } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { RolesService } from './roles.service';

const ROLE: GetRoleResponse = {
    id: 5,
    name: 'Support',
    description: null,
    is_built_in: false,
    scope: 'org',
    org_id: 9,
    org: { id: 9, name: 'Acme' },
    assigned_count: 0,
    permissions: [],
};

const CHANGE: UpdateRoleRequest = {
    entity_permission_changes: [{ entity_kind: 'file', entity_id: 31, actions: null, include_inside: true }],
};

describe('RolesService', () => {
    let service: RolesService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        service = TestBed.inject(RolesService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('previews a save as a dry run and keeps the listed role unchanged', async () => {
        service.createRole({ org_id: 9, name: 'Support', permissions: [] }).subscribe();
        httpMock.expectOne('/api/admin/roles/').flush(ROLE);

        const summary = firstValueFrom(service.updateRole(5, CHANGE, { dryRun: true }));

        const request = httpMock.expectOne('/api/admin/roles/5/?dry_run=true');
        expect(request.request.method).toBe('PATCH');
        expect(request.request.body).toEqual(CHANGE);
        request.flush({ changed: true, summary: ['File "hr": reset to default'] });
        expect(await summary).toEqual({ changed: true, summary: ['File "hr": reset to default'] });
        expect(service.customRoles()).toEqual([ROLE]);
    });

    it('saves without the dry-run flag and lists the saved role', () => {
        service.createRole({ org_id: 9, name: 'Support', permissions: [] }).subscribe();
        httpMock.expectOne('/api/admin/roles/').flush(ROLE);
        const saved: GetRoleResponse = {
            ...ROLE,
            permissions: [{ resource_type: 'flows', actions: [ActionCode.Read], auto_grant_new_entities: false }],
        };

        service.updateRole(5, CHANGE).subscribe();

        httpMock.expectOne('/api/admin/roles/5/').flush(saved);
        expect(service.customRoles()).toEqual([saved]);
    });

    it('duplicates a role into an organization and lists the copy', async () => {
        const copy: DuplicateRoleResponse = { ...ROLE, id: 6, name: 'Support copy', entity_permissions_copied: false };

        const response = firstValueFrom(service.duplicateRole(5, { name: 'Support copy', org_id: 12 }));

        const request = httpMock.expectOne('/api/admin/roles/5/duplicate/');
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toEqual({ name: 'Support copy', org_id: 12 });
        request.flush(copy);
        expect((await response).entity_permissions_copied).toBe(false);
        expect(service.customRoles()).toEqual([copy]);
    });
});
