import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { EntityKind, OwnRuleSummary, RoleEntityPermissionRow, RoleFileEntityPermissionRow } from '@shared/models';
import { Observable } from 'rxjs';

import { ApiGetRequest } from '../../../../core/models/api-request.model';
import { ConfigService } from '../../../../services/config';

interface ListEntitiesOptions {
    search?: string;
    page?: number;
    /** The backend default is 50, its maximum 200. */
    pageSize?: number;
    /** Required for a built-in role, which is listed in this organization, and for a role not created yet; a custom
     *  role ignores it. */
    orgId?: number;
}

/** One page of the items of a kind; the first page carries the summary of the whole kind, later pages `null`. */
export type EntityRowsPage = ApiGetRequest<RoleEntityPermissionRow> & { own_rule_summary: OwnRuleSummary | null };

/** One folder (`""` is the root), or a search over the whole tree: the backend takes one or the other. */
type FilesQuery = { parentPath: string } | { search: string };

/** The items in one folder or found by a search, with the summary of all files; `more_matches` only says something
 *  for a search. */
export interface FileRowsResponse {
    results: RoleFileEntityPermissionRow[];
    own_rule_summary: OwnRuleSummary;
    more_matches: boolean;
}

/** The items the role editor shows, each with the edited role's actions. Without a role (`roleId` null): the items of
 *  the organization in `orgId`, for a role not created yet, none of them with an action. */
@Injectable({ providedIn: 'root' })
export class RoleEntityPermissionsApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** GET /api/admin/roles/{id}/entity-permissions/?entity_kind=… (no role: without `{id}/`) — one page of the items
     *  of a kind and, on the first page, what the top state of the kind is computed from (for the whole kind,
     *  whatever the search). */
    listEntities(
        roleId: number | null,
        kind: Exclude<EntityKind, 'file'>,
        options: ListEntitiesOptions = {}
    ): Observable<EntityRowsPage> {
        let params = new HttpParams().set('entity_kind', kind);
        if (options.search) params = params.set('search', options.search);
        if (options.page !== undefined) params = params.set('page', String(options.page));
        if (options.pageSize !== undefined) params = params.set('page_size', String(options.pageSize));
        if (options.orgId !== undefined) params = params.set('org_id', String(options.orgId));
        return this.http.get<EntityRowsPage>(this.urlOf(roleId), { params });
    }

    /** GET /api/admin/roles/{id}/entity-permissions/files/?parent_path=… or ?search=… (no role: without `{id}/`) —
     *  the items directly in one folder (`""` is the root), or the first matches of a search with every folder above
     *  them; not paginated, with what the top state of files is computed from. */
    listFiles(roleId: number | null, query: FilesQuery, orgId?: number): Observable<FileRowsResponse> {
        let params =
            'search' in query
                ? new HttpParams().set('search', query.search)
                : new HttpParams().set('parent_path', query.parentPath);
        if (orgId !== undefined) params = params.set('org_id', String(orgId));
        return this.http.get<FileRowsResponse>(`${this.urlOf(roleId)}files/`, { params });
    }

    private urlOf(roleId: number | null): string {
        const role = roleId === null ? '' : `${roleId}/`;
        return `${this.configService.apiUrl}admin/roles/${role}entity-permissions/`;
    }
}
