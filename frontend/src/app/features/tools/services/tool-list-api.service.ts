import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';
import { Observable } from 'rxjs';

import { withPermission } from '../../../core/http/permission-context';
import { ConfigService } from '../../../services/config';
import { ToolListPage, ToolListQuery } from '../models/tool-list.model';

const EMPTY_PAGE: ToolListPage = {
    count: 0,
    next: null,
    previous: null,
    results: [],
    has_tools: false,
    has_exportable_tools: false,
};

/** `GET tool-list/`: one paged list of the organization's Python and MCP tools, filtered and sorted by the server. */
@Injectable({ providedIn: 'root' })
export class ToolListApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    getToolList(params: ToolListQuery & { limit: number; offset: number }): Observable<ToolListPage> {
        let httpParams = new HttpParams().set('limit', params.limit).set('offset', params.offset);
        if (params.search) httpParams = httpParams.set('search', params.search);
        if (params.type.length) httpParams = httpParams.set('type', params.type.join(','));
        if (params.usage.length) httpParams = httpParams.set('usage', params.usage.join(','));
        if (params.labels.length) httpParams = httpParams.set('labels', params.labels.join(','));
        if (params.unlabeled) httpParams = httpParams.set('unlabeled', 'true');
        if (params.sort !== 'default') httpParams = httpParams.set('sort', params.sort);
        return this.http.get<ToolListPage>(`${this.configService.apiUrl}tool-list/`, {
            params: httpParams,
            context: withPermission<ToolListPage>(ResourceCode.Tools, ActionCode.Read, EMPTY_PAGE),
        });
    }
}
