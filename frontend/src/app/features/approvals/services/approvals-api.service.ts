import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';
import {
    ApprovalListPage,
    ApprovalListQuery,
    ApprovalRequest,
    DecideApprovalRequest,
} from '../models/approval-request.model';

/** The approval requests the current user is a listed approver of, in the active org. */
@Injectable({ providedIn: 'root' })
export class ApprovalsApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    private get baseUrl(): string {
        return `${this.configService.apiUrl}approval-requests/`;
    }

    /** One page of a tab; a filter left empty is not sent, and the status filter only on the Closed tab. */
    getRequests(query: ApprovalListQuery): Observable<ApprovalListPage> {
        let params = new HttpParams()
            .set('status', query.status)
            .set('order', query.order)
            .set('limit', query.limit)
            .set('offset', query.offset);
        if (query.search) params = params.set('search', query.search);
        if (query.responseType) params = params.set('response_type', query.responseType);
        if (query.status === 'decided' && query.closedStatus) params = params.set('decided_status', query.closedStatus);
        return this.http.get<ApprovalListPage>(this.baseUrl, { params });
    }

    /** Decides or answers an open request; returns the decided request. */
    decide(requestId: number, body: DecideApprovalRequest): Observable<ApprovalRequest> {
        return this.http.post<ApprovalRequest>(`${this.baseUrl}${requestId}/decide/`, body);
    }

    /** The org's approvals stream, opened with a single-use SSE ticket. */
    streamUrl(orgId: number, ticket: string): string {
        return `${this.baseUrl}subscribe/${orgId}/?ticket=${encodeURIComponent(ticket)}`;
    }
}
