import { HttpClient, HttpContext, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import {
    ActionCode,
    BulkDeleteOptions,
    BulkDeleteResponse,
    FileAccessDroppedWarning,
    ResourceCode,
} from '@shared/models';
import { bulkDeleteParams } from '@shared/utils';
import { forkJoin, Observable, of } from 'rxjs';
import { map, switchMap } from 'rxjs/operators';

import { withPermission } from '../../../core/http/permission-context';
import { ApiGetRequest } from '../../../core/models/api-request.model';
import { ConfigService } from '../../../services/config';
import { ApproverCandidate } from '../../../visual-programming/core/models/human-approval-node.model';
import { GetScheduleTriggerNodeRequest } from '../../../visual-programming/core/models/schedule-trigger.model';
import { TelegramWebhookInfo } from '../../../visual-programming/core/models/telegram-trigger.model';
import {
    CreateGraphDtoRequest,
    CreateGraphFromVersionResponse,
    GetGraphLightRequest,
    GraphDto,
    GraphRestoreResponse,
    GraphVersionCreateRequest,
    GraphVersionDto,
    GraphVersionUpdateRequest,
    PatchGraphDtoRequest,
    SubflowUsage,
    UpdateGraphDtoRequest,
} from '../models/graph.model';
import { PreviewGraphVersionResponse } from '../models/graph-version-preview.model';

@Injectable({
    providedIn: 'root',
})
export class FlowsApiService {
    private http = inject(HttpClient);
    private configService = inject(ConfigService);

    private readonly httpHeaders = new HttpHeaders({
        'Content-Type': 'application/json',
    });

    private get apiUrl(): string {
        return `${this.configService.apiUrl}graphs/`;
    }

    getGraphs(): Observable<GraphDto[]> {
        return this.http
            .get<ApiGetRequest<GraphDto>>(this.apiUrl, {
                context: withPermission<ApiGetRequest<GraphDto>>(ResourceCode.Flows, ActionCode.Read, {
                    count: 0,
                    next: null,
                    previous: null,
                    results: [],
                }),
            })
            .pipe(map((response) => response.results.sort((a, b) => b.id - a.id)));
    }

    getGraphsLight(params?: { label_id?: number; no_label?: boolean }): Observable<GetGraphLightRequest[]> {
        let httpParams = new HttpParams();
        if (params?.label_id !== undefined) {
            httpParams = httpParams.set('label_id', params.label_id.toString());
        }
        if (params?.no_label) {
            httpParams = httpParams.set('no_label', 'true');
        }
        return this.getAllFlowPages<GetGraphLightRequest>(`${this.configService.apiUrl}graph-light/`, httpParams).pipe(
            map((results) => results.sort((a, b) => b.id - a.id))
        );
    }

    getGraphById(id: number, forceRefresh = false): Observable<GraphDto> {
        const params = forceRefresh ? new HttpParams().set('_ts', Date.now().toString()) : undefined;
        return this.http.get<GraphDto>(`${this.apiUrl}${id}/`, { params });
    }

    createGraph(graph: CreateGraphDtoRequest): Observable<GraphDto> {
        return this.http.post<GraphDto>(this.apiUrl, graph, {
            headers: this.httpHeaders,
        });
    }

    updateGraph(id: number, graph: UpdateGraphDtoRequest): Observable<GraphDto> {
        return this.http.put<GraphDto>(`${this.apiUrl}${id}/`, graph, {
            headers: this.httpHeaders,
        });
    }

    patchGraph(id: number, fields: PatchGraphDtoRequest): Observable<GraphDto> {
        return this.http.patch<GraphDto>(`${this.apiUrl}${id}/`, fields, {
            headers: this.httpHeaders,
        });
    }

    /** Active members of the flow's organization a Human approval node can list, at most 50, matched by name or email. */
    getApproverCandidates(graphId: number, search: string): Observable<ApproverCandidate[]> {
        const params = search ? new HttpParams().set('search', search) : undefined;
        return this.http.get<ApproverCandidate[]>(`${this.apiUrl}${graphId}/approver-candidates/`, { params });
    }

    /** `stop_waiting_sessions: true` in `payload` stops the sessions of the flow that wait for approval. */
    bulkSaveGraph(graphId: number, payload: Record<string, unknown>, context?: HttpContext): Observable<GraphDto> {
        return this.http.post<GraphDto>(`${this.apiUrl}${graphId}/save/`, payload, {
            headers: this.httpHeaders,
            context,
        });
    }

    /** With `stopWaitingSessions`, the sessions of these flows that wait for approval are stopped. */
    bulkDeleteGraphs(
        ids: number[],
        options: BulkDeleteOptions & { stopWaitingSessions?: boolean } = {}
    ): Observable<BulkDeleteResponse> {
        let params = bulkDeleteParams(options);
        if (options.stopWaitingSessions) {
            params = params.set('stop_waiting_sessions', 'true');
        }
        return this.http.post<BulkDeleteResponse>(`${this.apiUrl}bulk-delete/`, { ids }, { params });
    }

    /** The copy, with the file access it did not keep (`warnings`). */
    copyGraph(id: number, name: string): Observable<GraphDto & { warnings?: FileAccessDroppedWarning[] }> {
        return this.http.post<GraphDto & { warnings?: FileAccessDroppedWarning[] }>(
            `${this.apiUrl}${id}/copy/`,
            { name },
            {
                headers: this.httpHeaders,
            }
        );
    }

    getGraphStatus(runId: string): Observable<Record<string, unknown>> {
        return this.http.get<Record<string, unknown>>(`${this.configService.apiUrl}graph_runs/${runId}/status/`);
    }

    saveGraphVersion(payload: GraphVersionCreateRequest): Observable<GraphVersionDto> {
        return this.http.post<GraphVersionDto>(`${this.configService.apiUrl}graph-versions/`, payload, {
            headers: this.httpHeaders,
        });
    }

    getGraphVersions(graphId: number): Observable<GraphVersionDto[]> {
        const params = new HttpParams().set('graph_id', graphId.toString());
        return this.getAllFlowPages<GraphVersionDto>(`${this.configService.apiUrl}graph-versions/`, params);
    }

    updateGraphVersion(id: number, data: GraphVersionUpdateRequest): Observable<GraphVersionDto> {
        return this.http.patch<GraphVersionDto>(`${this.configService.apiUrl}graph-versions/${id}/`, data, {
            headers: this.httpHeaders,
        });
    }

    /** With `stopWaitingSessions`, the sessions of the flow that wait for approval are stopped. */
    restoreGraphVersion(
        id: number,
        backup = true,
        saveVersion?: number,
        stopWaitingSessions = false
    ): Observable<GraphRestoreResponse> {
        const params = backup ? new HttpParams().set('backup', 'true') : undefined;
        const body = {
            ...(saveVersion !== undefined ? { save_version: saveVersion } : {}),
            ...(stopWaitingSessions ? { stop_waiting_sessions: true } : {}),
        };
        return this.http.post<GraphRestoreResponse>(`${this.configService.apiUrl}graph-versions/${id}/restore/`, body, {
            headers: this.httpHeaders,
            params,
        });
    }

    bulkDeleteGraphVersions(ids: number[], options: BulkDeleteOptions = {}): Observable<BulkDeleteResponse> {
        return this.http.post<BulkDeleteResponse>(
            `${this.configService.apiUrl}graph-versions/bulk-delete/`,
            { ids },
            { params: bulkDeleteParams(options) }
        );
    }

    getScheduleTriggerNode(id: number): Observable<GetScheduleTriggerNodeRequest> {
        return this.http.get<GetScheduleTriggerNodeRequest>(
            `${this.configService.apiUrl}schedule-trigger-nodes/${id}/`
        );
    }

    getTelegramTriggerWebhookInfo(id: number): Observable<TelegramWebhookInfo> {
        return this.http.get<TelegramWebhookInfo>(
            `${this.configService.apiUrl}telegram-trigger-nodes/${id}/webhook-info/`
        );
    }

    /** Points the bot key's Telegram webhook at this node; answers with the fresh webhook-info. */
    registerTelegramTriggerWebhook(id: number): Observable<TelegramWebhookInfo> {
        return this.http.post<TelegramWebhookInfo>(
            `${this.configService.apiUrl}telegram-trigger-nodes/${id}/register-webhook/`,
            {}
        );
    }

    createGraphFromVersion(versionId: number): Observable<CreateGraphFromVersionResponse> {
        return this.http.post<CreateGraphFromVersionResponse>(
            `${this.configService.apiUrl}graph-versions/${versionId}/create-graph/`,
            {},
            { headers: this.httpHeaders }
        );
    }

    previewGraphVersion(versionId: number): Observable<PreviewGraphVersionResponse> {
        return this.http.get<PreviewGraphVersionResponse>(
            `${this.configService.apiUrl}graph-versions/${versionId}/preview/`
        );
    }

    /**
     * The flows using this flow as a subflow: `parent_flows` names every one (a null `id` for a flow the user
     * cannot view); `parent_flow_ids` lists only the ones the user can view.
     */
    getSubflowUsage(graphId: number): Observable<SubflowUsage> {
        return this.http.get<SubflowUsage>(`${this.apiUrl}${graphId}/subflow-usage/`);
    }

    getRunRefusal(graphId: number): Observable<string | null> {
        return this.http
            .get<{ run_refusal: string | null }>(`${this.apiUrl}${graphId}/run-check/`)
            .pipe(map(({ run_refusal }) => run_refusal));
    }

    /** Loads every page of a paginated flows list: the first page, then all remaining pages in parallel.
     *  Only the query string of `next` is used: its host and scheme come from the proxy-forwarded
     *  headers and can be wrong, so every page is requested at the original `url`. */
    private getAllFlowPages<T extends { id: number }>(url: string, params: HttpParams): Observable<T[]> {
        return this.getFlowPage<T>(url, params).pipe(
            switchMap((firstPage) => {
                if (!firstPage.next) {
                    return of(firstPage.results);
                }
                const nextPageParams = this.getQueryParams(firstPage.next);
                const pageSize = Number(nextPageParams.get('limit')) || firstPage.results.length;
                const remainingPages: Observable<ApiGetRequest<T>>[] = [];
                if (pageSize > 0) {
                    for (let offset = pageSize; offset < firstPage.count; offset += pageSize) {
                        remainingPages.push(this.getFlowPage<T>(url, nextPageParams.set('offset', offset.toString())));
                    }
                }
                if (remainingPages.length === 0) {
                    return of(firstPage.results);
                }
                return forkJoin(remainingPages).pipe(map((pages) => this.mergeUniqueById([firstPage, ...pages])));
            })
        );
    }

    /** Rows can shift between pages when a flow is created or deleted mid-fetch; the first occurrence wins. */
    private mergeUniqueById<T extends { id: number }>(pages: ApiGetRequest<T>[]): T[] {
        const seenIds = new Set<number>();
        return pages
            .flatMap((page) => page.results)
            .filter((item) => {
                if (seenIds.has(item.id)) {
                    return false;
                }
                seenIds.add(item.id);
                return true;
            });
    }

    private getQueryParams(pageUrl: string): HttpParams {
        const queryString = new URL(pageUrl, window.location.origin).search.substring(1);
        return new HttpParams({ fromString: queryString });
    }

    private getFlowPage<T>(url: string, params?: HttpParams): Observable<ApiGetRequest<T>> {
        return this.http.get<ApiGetRequest<T>>(url, {
            params,
            context: withPermission<ApiGetRequest<T>>(ResourceCode.Flows, ActionCode.Read, {
                count: 0,
                next: null,
                previous: null,
                results: [],
            }),
        });
    }
}
