import { HttpClient, HttpContext } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';
import { Observable } from 'rxjs';

import { withPermission } from '../../../core/http/permission-context';
import { SKIP_FORBIDDEN_RELOAD } from '../../../core/interceptors/skip-forbidden-reload.context';
import { ConfigService } from '../../../services/config';
import {
    ExampleFlowDetail,
    ExampleFlowLabel,
    ExampleFlowListItem,
    ExampleFlowSaveOptions,
    SaveExampleAsFlowRequest,
    SaveExampleAsFlowResponse,
} from '../models/example-flow.model';

/**
 * The read-only catalog of example flows. A 403 from `save-options` or `save-as-flow` is the role's fixed limit (no
 * access to AI models, collections, or to creating what the example needs), which the dialog shows itself; it is no
 * sign of stale permissions, so it must not reload the page.
 */
@Injectable({ providedIn: 'root' })
export class ExampleFlowsApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    private get apiUrl(): string {
        return this.configService.apiUrl;
    }

    list(): Observable<ExampleFlowListItem[]> {
        return this.http.get<ExampleFlowListItem[]>(`${this.apiUrl}example-flows/`, {
            context: withPermission<ExampleFlowListItem[]>(ResourceCode.Flows, ActionCode.Read, []),
        });
    }

    labels(): Observable<ExampleFlowLabel[]> {
        return this.http.get<ExampleFlowLabel[]>(`${this.apiUrl}example-flow-labels/`, {
            context: withPermission<ExampleFlowLabel[]>(ResourceCode.Flows, ActionCode.Read, []),
        });
    }

    get(slug: string): Observable<ExampleFlowDetail> {
        return this.http.get<ExampleFlowDetail>(this.exampleUrl(slug));
    }

    saveOptions(slug: string): Observable<ExampleFlowSaveOptions> {
        return this.http.get<ExampleFlowSaveOptions>(`${this.exampleUrl(slug)}save-options/`, {
            context: new HttpContext().set(SKIP_FORBIDDEN_RELOAD, true),
        });
    }

    saveAsFlow(slug: string, body: SaveExampleAsFlowRequest): Observable<SaveExampleAsFlowResponse> {
        return this.http.post<SaveExampleAsFlowResponse>(`${this.exampleUrl(slug)}save-as-flow/`, body, {
            context: new HttpContext().set(SKIP_FORBIDDEN_RELOAD, true),
        });
    }

    private exampleUrl(slug: string): string {
        return `${this.apiUrl}example-flows/${encodeURIComponent(slug)}/`;
    }
}
