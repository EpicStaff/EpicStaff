import { HttpClient, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import {
    ActionCode,
    AdminCreateUserRequest,
    AdminCreateUserResponse,
    ResourceCode,
    UserDeleteReport,
} from '@shared/models';
import { EMPTY, expand, map, Observable, reduce } from 'rxjs';

import { withCrossOrgPermission } from '../../../../core/http/permission-context';
import { ApiGetRequest, LIST_ALL_PAGE_SIZE } from '../../../../core/models/api-request.model';
import { ConfigService } from '../../../../services/config';

export interface ListAdminUsersParams {
    orgIds?: number[];
    page?: number;
    pageSize?: number;
    search?: string;
    isActive?: boolean;
}

@Injectable({
    providedIn: 'root',
})
export class AdminUserService {
    private readonly configService = inject(ConfigService);
    private readonly http = inject(HttpClient);

    private readonly httpHeaders = new HttpHeaders({
        'Content-Type': 'application/json',
    });

    private get apiUrl(): string {
        return this.configService.apiUrl + 'admin/users/';
    }

    createUser(dto: AdminCreateUserRequest): Observable<AdminCreateUserResponse> {
        return this.http.post<AdminCreateUserResponse>(this.apiUrl, dto, {
            headers: this.httpHeaders,
        });
    }

    getUsers(params: ListAdminUsersParams = {}): Observable<ApiGetRequest<AdminCreateUserResponse>> {
        let httpParams = new HttpParams();
        if (params.orgIds?.length) httpParams = httpParams.set('org_ids', params.orgIds.join(','));
        if (params.page !== undefined) httpParams = httpParams.set('page', String(params.page));
        if (params.pageSize !== undefined) httpParams = httpParams.set('page_size', String(params.pageSize));
        if (params.search) httpParams = httpParams.set('search', params.search);
        if (params.isActive !== undefined) httpParams = httpParams.set('is_active', String(params.isActive));
        return this.http.get<ApiGetRequest<AdminCreateUserResponse>>(this.apiUrl, {
            params: httpParams,
            context: withCrossOrgPermission<ApiGetRequest<AdminCreateUserResponse>>(
                ResourceCode.Memberships,
                ActionCode.Read,
                { count: 0, next: null, previous: null, results: [] }
            ),
        });
    }

    /** Every user the caller can read with `params`: all pages of `getUsers`, one after another. */
    getAllUsers(params: ListAdminUsersParams = {}): Observable<AdminCreateUserResponse[]> {
        const fetchPage = (page: number) =>
            this.getUsers({ ...params, page, pageSize: LIST_ALL_PAGE_SIZE }).pipe(
                map((response) => ({ page, response }))
            );
        return fetchPage(1).pipe(
            expand(({ page, response }) => (response.next ? fetchPage(page + 1) : EMPTY)),
            reduce((users, { response }) => [...users, ...response.results], [] as AdminCreateUserResponse[])
        );
    }

    grantSuperadmin(userId: number): Observable<void> {
        return this.http.post<void>(
            `${this.apiUrl}${userId}/grant-superadmin/`,
            {},
            {
                headers: this.httpHeaders,
            }
        );
    }

    revokeSuperadmin(userId: number): Observable<void> {
        return this.http.post<void>(
            `${this.apiUrl}${userId}/revoke-superadmin/`,
            {},
            {
                headers: this.httpHeaders,
            }
        );
    }

    deactivateUser(userId: number): Observable<void> {
        return this.http.post<void>(`${this.apiUrl}${userId}/deactivate/`, {}, { headers: this.httpHeaders });
    }

    reactivateUser(userId: number): Observable<void> {
        return this.http.post<void>(`${this.apiUrl}${userId}/reactivate/`, {}, { headers: this.httpHeaders });
    }

    resetPassword(userId: number): Observable<void> {
        return this.http.post<void>(`${this.apiUrl}${userId}/reset-password/`, {}, { headers: this.httpHeaders });
    }

    /** The verification phrase is sent as the request body only when given (the real delete). */
    deleteUser(userId: number, dryRun: boolean, verificationPhrase?: string): Observable<UserDeleteReport> {
        return this.http.delete<UserDeleteReport>(`${this.apiUrl}${userId}/`, {
            headers: this.httpHeaders,
            params: new HttpParams().set('dry_run', String(dryRun)),
            body: verificationPhrase === undefined ? undefined : { verification_phrase: verificationPhrase },
        });
    }
}
