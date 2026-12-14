import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';
import { ApprovalListStatus, ApprovalRequest, DecideApprovalRequest } from '../models/approval-request.model';

/** The approval requests the current user is a listed approver of, in the active org. */
@Injectable({ providedIn: 'root' })
export class ApprovalsApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    private get baseUrl(): string {
        return `${this.configService.apiUrl}approval-requests/`;
    }

    /** One page of the open or the decided requests, newest first. */
    getRequests(status: ApprovalListStatus, limit: number, offset: number): Observable<ApiGetRequest<ApprovalRequest>> {
        const params = new HttpParams().set('status', status).set('limit', limit).set('offset', offset);
        return this.http.get<ApiGetRequest<ApprovalRequest>>(this.baseUrl, { params });
    }

    /** Decides or answers an open request; returns the decided request. */
    decide(requestId: number, body: DecideApprovalRequest): Observable<ApprovalRequest> {
        return this.http.post<ApprovalRequest>(`${this.baseUrl}${requestId}/decide/`, body);
    }
}
