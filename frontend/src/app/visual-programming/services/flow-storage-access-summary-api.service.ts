import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../services/config';
import { FlowStorageAccessSummary } from '../core/models/flow-storage-access-summary.model';

@Injectable({ providedIn: 'root' })
export class FlowStorageAccessSummaryApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    /** The saved flow's file access as the reader sees it: its Flow files and its nodes with file access. */
    getSummary(flowId: number): Observable<FlowStorageAccessSummary> {
        return this.http.get<FlowStorageAccessSummary>(
            `${this.configService.apiUrl}graphs/${flowId}/storage-access-summary/`
        );
    }
}
