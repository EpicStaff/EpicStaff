import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import {
    ActionCode,
    CreateOrganizationRequest,
    GetOrganizationResponse,
    OrganizationDeleteReport,
    OrganizationRetention,
    OrganizationRetentionUpdate,
    ResourceCode,
    UpdateOrganizationRequest,
} from '@shared/models';
import { EMPTY, expand, map, Observable, reduce } from 'rxjs';

import { withCrossOrgPermission } from '../../../../core/http/permission-context';
import { ApiGetRequest } from '../../../../core/models/api-request.model';
import { ConfigService } from '../../../../services/config';
import {
    ModelPolicyKind,
    ModelPolicyProvider,
    ModelPolicyTier,
    OrganizationModelPolicy,
} from '../../models/model-policy.model';

/** The backend's `max_page_size` for admin lists: the fewest requests for the whole list. */
const LIST_ALL_PAGE_SIZE = 200;

export interface ListOrganizationsParams {
    is_active?: boolean[];
    search?: string;
    ordering?: string;
    page?: number;
    page_size?: number;
}

@Injectable({
    providedIn: 'root',
})
export class AdminOrganizationsService {
    private readonly configService = inject(ConfigService);
    private readonly http = inject(HttpClient);

    private get apiUrl(): string {
        return this.configService.apiUrl + 'admin/organizations/';
    }

    createOrganization(data: CreateOrganizationRequest): Observable<GetOrganizationResponse> {
        return this.http.post<GetOrganizationResponse>(this.apiUrl, data);
    }

    /** GET /api/admin/organizations/ — paginated + permission-aware. */
    list(params: ListOrganizationsParams = {}): Observable<ApiGetRequest<GetOrganizationResponse>> {
        let httpParams = new HttpParams();
        if (params.is_active !== undefined && params.is_active.length === 1) {
            httpParams = httpParams.set('is_active', String(params.is_active[0]));
        }
        if (params.search) httpParams = httpParams.set('search', params.search);
        if (params.ordering) httpParams = httpParams.set('ordering', params.ordering);
        if (params.page !== undefined) httpParams = httpParams.set('page', String(params.page));
        if (params.page_size !== undefined) httpParams = httpParams.set('page_size', String(params.page_size));
        return this.http.get<ApiGetRequest<GetOrganizationResponse>>(this.apiUrl, {
            params: httpParams,
            context: withCrossOrgPermission<ApiGetRequest<GetOrganizationResponse>>(
                ResourceCode.Organizations,
                ActionCode.Read,
                { count: 0, next: null, previous: null, results: [] }
            ),
        });
    }

    /** Every organization the caller can read: all pages of `list`, one after another. */
    listAll(): Observable<GetOrganizationResponse[]> {
        const fetchPage = (page: number) =>
            this.list({ page, page_size: LIST_ALL_PAGE_SIZE }).pipe(map((response) => ({ page, response })));
        return fetchPage(1).pipe(
            expand(({ page, response }) => (response.next ? fetchPage(page + 1) : EMPTY)),
            reduce(
                (organizations, { response }) => [...organizations, ...response.results],
                [] as GetOrganizationResponse[]
            )
        );
    }

    updateOrganization(id: number, data: UpdateOrganizationRequest): Observable<GetOrganizationResponse> {
        return this.http.patch<GetOrganizationResponse>(`${this.apiUrl}${id}/`, data);
    }

    deactivateOrganization(id: number): Observable<void> {
        return this.http.post<void>(`${this.apiUrl}${id}/deactivate/`, {});
    }

    reactivateOrganization(id: number): Observable<void> {
        return this.http.post<void>(`${this.apiUrl}${id}/reactivate/`, {});
    }

    getRetention(id: number): Observable<OrganizationRetention> {
        return this.http.get<OrganizationRetention>(`${this.apiUrl}${id}/retention/`);
    }

    /** Send only the changed types; an empty body is rejected with 400. */
    updateRetention(id: number, data: OrganizationRetentionUpdate): Observable<OrganizationRetention> {
        return this.http.patch<OrganizationRetention>(`${this.apiUrl}${id}/retention/`, data);
    }

    getModelPolicy(id: number): Observable<OrganizationModelPolicy> {
        return this.http.get<OrganizationModelPolicy>(`${this.apiUrl}${id}/model-policy/`);
    }

    /** Unsent fields are left unchanged. A non-superadmin may send only the enabled lists. */
    updateModelPolicy(id: number, data: Partial<OrganizationModelPolicy>): Observable<OrganizationModelPolicy> {
        return this.http.patch<OrganizationModelPolicy>(`${this.apiUrl}${id}/model-policy/`, data);
    }

    getModelPolicyModels(id: number, kind: ModelPolicyKind, tier: ModelPolicyTier): Observable<ModelPolicyProvider[]> {
        return this.http.get<ModelPolicyProvider[]>(`${this.apiUrl}${id}/model-policy/models/`, {
            params: new HttpParams().set('kind', kind).set('tier', tier),
        });
    }

    /** The verification phrase is sent as the request body only when given (the real delete). */
    deleteOrganization(id: number, dryRun: boolean, verificationPhrase?: string): Observable<OrganizationDeleteReport> {
        return this.http.delete<OrganizationDeleteReport>(`${this.apiUrl}${id}/`, {
            params: new HttpParams().set('dry_run', String(dryRun)),
            body: verificationPhrase === undefined ? undefined : { verification_phrase: verificationPhrase },
        });
    }
}
