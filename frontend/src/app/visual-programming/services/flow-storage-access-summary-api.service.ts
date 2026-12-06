import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../services/config';
import { FlowStorageAccessSummaryItem } from '../core/models/flow-storage-access-summary.model';

@Injectable({ providedIn: 'root' })
export class FlowStorageAccessSummaryApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** Every file and folder the flow's nodes may act on, ordered by path. */
    getSummary(flowId: number): Observable<FlowStorageAccessSummaryItem[]> {
        return this.http.get<FlowStorageAccessSummaryItem[]>(
            `${this.configService.apiUrl}graphs/${flowId}/storage-access-summary/`
        );
    }
}
