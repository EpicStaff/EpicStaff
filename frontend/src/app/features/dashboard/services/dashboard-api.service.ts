import { HttpClient, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { Observable } from 'rxjs';

import { ConfigService } from '../../../services/config';
import { DashboardPeriodUnit, DashboardRunType } from '../models/dashboard-filters.model';
import { DashboardActiveTriggersPage, DashboardActiveTriggersQuery } from '../models/dashboard-report.model';
import { DashboardRange, toIsoDate } from '../utils/dashboard-range.util';

@Injectable({ providedIn: 'root' })
export class DashboardApiService {
    private readonly http = inject(HttpClient);
    private readonly configService = inject(ConfigService);

    getReport<T>(): Observable<T> {
        return this.http.get<T>(`${this.configService.apiUrl}dashboard/report/`);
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
