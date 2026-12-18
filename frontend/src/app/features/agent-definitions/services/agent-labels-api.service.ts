import { HttpClient, HttpHeaders } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { ActionCode, CreateLabelRequest, LabelDto, PatchLabelRequest, ResourceCode } from '@shared/models';
import { LabelsApi } from '@shared/services';
import { map, Observable } from 'rxjs';

import { withPermission } from '../../../core/http/permission-context';
import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';

/** One label tree's endpoint: the agent and shared-surface trees differ only in their path. */
@Injectable()
abstract class LabelTreeApi implements LabelsApi {
    protected abstract readonly path: string;
    /** What the labels go on; reading them takes Read on it. */
    protected abstract readonly resource: ResourceCode;

    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);
    private readonly headers = new HttpHeaders({ 'Content-Type': 'application/json' });

    private get baseUrl(): string {
        return this.configService.apiUrl + this.path;
    }

    getLabels(): Observable<LabelDto[]> {
        const context = withPermission<ApiGetRequest<LabelDto>>(this.resource, ActionCode.Read, {
            count: 0,
            next: null,
            previous: null,
            results: [],
        });
        return this.http
            .get<ApiGetRequest<LabelDto>>(this.baseUrl, { context })
            .pipe(map((response) => response.results));
    }

    createLabel(body: CreateLabelRequest): Observable<LabelDto> {
        return this.http.post<LabelDto>(this.baseUrl, body, { headers: this.headers });
    }

    patchLabel(labelId: number, body: PatchLabelRequest): Observable<LabelDto> {
        return this.http.patch<LabelDto>(`${this.baseUrl}${labelId}/`, body, { headers: this.headers });
    }

    deleteLabel(labelId: number): Observable<void> {
        return this.http.delete<void>(`${this.baseUrl}${labelId}/`, { headers: this.headers });
    }
}

/** Labels of agents. */
@Injectable({ providedIn: 'root' })
export class AgentLabelsApiService extends LabelTreeApi {
    protected readonly path = 'agent-labels/';
    protected readonly resource = ResourceCode.Agents;
}

/** Labels of shared surfaces: a tree of its own, apart from the agents'. */
@Injectable({ providedIn: 'root' })
export class SurfaceLabelsApiService extends LabelTreeApi {
    protected readonly path = 'surface-labels/';
    protected readonly resource = ResourceCode.Surfaces;
}
