import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { EntityKind, RoleEntityPermissionRow, RoleFileEntityPermissionRow } from '@shared/models';
import { map, Observable } from 'rxjs';

import { ApiGetRequest } from '../../../../core/models/api-request.model';
import { ConfigService } from '../../../../services/config';

interface ListEntitiesOptions {
    search?: string;
    page?: number;
    /** The backend default is 50, its maximum 200. */
    pageSize?: number;
    /** Required for a built-in role, which is listed in this organization; a custom role ignores it. */
    orgId?: number;
}

/** The items the role editor shows, each with the edited role's actions. */
@Injectable({ providedIn: 'root' })
export class RoleEntityPermissionsApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** GET /api/admin/roles/{id}/entity-permissions/?entity_kind=… — one page of the items of a kind. */
    listEntities(
        roleId: number,
        kind: Exclude<EntityKind, 'file'>,
        options: ListEntitiesOptions = {}
    ): Observable<ApiGetRequest<RoleEntityPermissionRow>> {
        let params = new HttpParams().set('entity_kind', kind);
        if (options.search) params = params.set('search', options.search);
        if (options.page !== undefined) params = params.set('page', String(options.page));
        if (options.pageSize !== undefined) params = params.set('page_size', String(options.pageSize));
        if (options.orgId !== undefined) params = params.set('org_id', String(options.orgId));
        return this.http.get<ApiGetRequest<RoleEntityPermissionRow>>(this.urlOf(roleId), { params });
    }

    /** GET /api/admin/roles/{id}/entity-permissions/files/?parent_path=… — the items directly in one folder
     *  (`""` is the root), not paginated. */
    listFiles(roleId: number, parentPath: string, orgId?: number): Observable<RoleFileEntityPermissionRow[]> {
        let params = new HttpParams().set('parent_path', parentPath);
        if (orgId !== undefined) params = params.set('org_id', String(orgId));
        return this.http
            .get<{ results: RoleFileEntityPermissionRow[] }>(`${this.urlOf(roleId)}files/`, { params })
            .pipe(map((response) => response.results));
    }

    private urlOf(roleId: number): string {
        return `${this.configService.apiUrl}admin/roles/${roleId}/entity-permissions/`;
    }
}
