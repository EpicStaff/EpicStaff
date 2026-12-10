import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';
import { DashboardPeriodUnit, DashboardRunType } from '../models/dashboard-filters.model';
import {
    DashboardActiveTriggersPage,
    DashboardActiveTriggersQuery,
    DashboardLive,
} from '../models/dashboard-report.model';
import {
    DashboardFlowsPage,
    DashboardFlowsQuery,
    DashboardSourcesPage,
    DashboardSourcesQuery,
} from '../models/dashboard-stats.model';
import { DashboardRange, toIsoDate } from '../utils/dashboard-range.util';

@Injectable({ providedIn: 'root' })
export class DashboardApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    getReport<T>(): Observable<T> {
        return this.http.get<T>(`${this.configService.apiUrl}dashboard/report/`);
    }

    getLive(): Observable<DashboardLive> {
        return this.http.get<DashboardLive>(`${this.configService.apiUrl}dashboard/live/`);
    }

    getStats<T>(
        { from, to }: DashboardRange,
        group: DashboardPeriodUnit,
        runType: DashboardRunType = DashboardRunType.All
    ): Observable<T> {
        const params = new HttpParams()
            .set('from', toIsoDate(from))
            .set('to', toIsoDate(to))
            .set('group', group)
            .set('run_type', runType);
        return this.http.get<T>(`${this.configService.apiUrl}dashboard/stats/`, { params });
    }

    getFlows({
        range,
        runType,
        ordering,
        graphIds,
        source,
        limit,
        offset,
    }: DashboardFlowsQuery): Observable<DashboardFlowsPage> {
        const params = new HttpParams({
            fromObject: {
                from: toIsoDate(range.from),
                to: toIsoDate(range.to),
                run_type: runType,
                ordering,
                graph_id: graphIds,
                limit,
                offset,
                ...(source ? { source_kind: source.kind, source_ref: source.ref } : {}),
            },
        });
        return this.http.get<DashboardFlowsPage>(`${this.configService.apiUrl}dashboard/flows/`, { params });
    }

    getSources({
        range,
        ordering,
        sourceKinds,
        graphIds = [],
        limit,
        offset,
    }: DashboardSourcesQuery): Observable<DashboardSourcesPage> {
        const params = new HttpParams({
            fromObject: {
                from: toIsoDate(range.from),
                to: toIsoDate(range.to),
                ordering,
                source_kind: sourceKinds,
                graph_id: graphIds,
                limit,
                offset,
            },
        });
        return this.http.get<DashboardSourcesPage>(`${this.configService.apiUrl}dashboard/sources/`, { params });
    }

    getActiveTriggers({
        limit,
        offset,
        triggerTypes,
        graphIds,
    }: DashboardActiveTriggersQuery): Observable<DashboardActiveTriggersPage> {
        const params = new HttpParams({
            fromObject: { limit, offset, trigger_type: triggerTypes, graph_id: graphIds },
        });
        return this.http.get<DashboardActiveTriggersPage>(`${this.configService.apiUrl}dashboard/active-triggers/`, {
            params,
        });
    }
}
