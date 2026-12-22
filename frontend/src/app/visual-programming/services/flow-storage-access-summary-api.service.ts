import { HttpClient } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../services/config';
import { FlowFilePermission } from '../core/models/flow-files.model';
import { FlowStorageAccessPreview, FlowStorageAccessSummary } from '../core/models/flow-storage-access-summary.model';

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

    /**
     * What saving `rows` as the flow's Flow files would change for its nodes, as the reader may see it. The rows go in
     * the save's shape: a row of a file the reader can't see (`storage_file: null`) as it is.
     */
    previewAccess(flowId: number, rows: readonly FlowFilePermission[]): Observable<FlowStorageAccessPreview> {
        return this.http.post<FlowStorageAccessPreview>(
            `${this.configService.apiUrl}graphs/${flowId}/storage-access-preview/`,
            { storage_file_permissions: rows.map(({ storage_file, actions }) => ({ storage_file, actions })) }
        );
    }
}
