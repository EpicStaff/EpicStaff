import { HttpClient, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Injectable, signal } from '@angular/core';
import { ActionCode, FileAccessDroppedWarning, ResourceCode } from '@shared/models';
import { fetchAllPages } from '@shared/utils';
import { Observable, tap } from 'rxjs';

import { withPermission } from '../../../core/http/permission-context';
import { ApiGetRequest } from '../../../core/models/api-request.model';
import { InspectResult } from '../../../core/models/review-item.model';
import { ConfigService } from '../../../services/config';
import {
    AgentDefinition,
    CreateAgentDefinitionRequest,
    PartialUpdateAgentDefinitionRequest,
} from '../models/agent-definition.model';

/** The backend's page cap (`max_limit`): one request for most organizations. */
const AGENT_DEFINITIONS_PAGE_LIMIT = 1000;

@Injectable({ providedIn: 'root' })
export class AgentDefinitionsApiService {
    private readonly http: HttpClient = inject(HttpClient);
    private readonly configService: ConfigService = inject(ConfigService);

    private readonly httpHeaders = new HttpHeaders({ 'Content-Type': 'application/json' });

    private readonly definitionsSignal = signal<AgentDefinition[]>([]);
    public readonly definitions = this.definitionsSignal.asReadonly();

    private get baseUrl(): string {
        return `${this.configService.apiUrl}agent-definitions/`;
    }

    /** Every agent the user can see, all pages: a caller judges an agent missing from it as one they can't see. */
    getAgentDefinitions(): Observable<AgentDefinition[]> {
        return fetchAllPages(
            (limit, offset) =>
                this.http.get<ApiGetRequest<AgentDefinition>>(this.baseUrl, {
                    params: new HttpParams().set('limit', limit).set('offset', offset),
                    context: withPermission<ApiGetRequest<AgentDefinition>>(ResourceCode.Agents, ActionCode.Read, {
                        count: 0,
                        next: null,
                        previous: null,
                        results: [],
                    }),
                }),
            AGENT_DEFINITIONS_PAGE_LIMIT
        );
    }

    /** Fetches agent definitions fresh and publishes them into the shared `definitions` signal. */
    refreshDefinitions(): Observable<AgentDefinition[]> {
        return this.getAgentDefinitions().pipe(tap((defs) => this.definitionsSignal.set(defs)));
    }

    getById(id: number): Observable<AgentDefinition> {
        return this.http.get<AgentDefinition>(`${this.baseUrl}${id}/`, { headers: this.httpHeaders });
    }

    create(body: CreateAgentDefinitionRequest): Observable<AgentDefinition> {
        return this.http.post<AgentDefinition>(this.baseUrl, body, { headers: this.httpHeaders });
    }

    partialUpdate(id: number, body: PartialUpdateAgentDefinitionRequest): Observable<AgentDefinition> {
        return this.http.patch<AgentDefinition>(`${this.baseUrl}${id}/`, body, { headers: this.httpHeaders });
    }

    delete(id: number): Observable<void> {
        return this.http.delete<void>(`${this.baseUrl}${id}/`, { headers: this.httpHeaders });
    }

    inspectImport(file: File): Observable<InspectResult> {
        const form = new FormData();
        form.append('file', file);
        return this.http.post<InspectResult>(`${this.baseUrl}import/inspect/`, form);
    }

    importAgents(file: File, importLabels = true): Observable<Record<string, unknown>> {
        const form = new FormData();
        form.append('file', file);
        form.append('import_labels', String(importLabels));
        return this.http.post<Record<string, unknown>>(`${this.baseUrl}import/`, form);
    }

    /**
     * The server clones the agent with its owned surfaces and names the copy ("X #2", "X #3", ...); `warnings` names
     * the file access the copy did not keep.
     */
    copy(id: number): Observable<AgentDefinition & { warnings?: FileAccessDroppedWarning[] }> {
        return this.http.post<AgentDefinition & { warnings?: FileAccessDroppedWarning[] }>(
            `${this.baseUrl}${id}/copy/`,
            {},
            { headers: this.httpHeaders }
        );
    }
}
