import { inject, Injectable } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { forkJoin } from 'rxjs';

import { DashboardStats } from '../models/dashboard-stats.model';
import { toPreviousRange } from '../utils/dashboard-range.util';
import { DashboardApiService } from './dashboard-api.service';
import { DashboardFiltersService } from './dashboard-filters.service';

@Injectable()
export class DashboardStatsService {
    private readonly api = inject(DashboardApiService);
    private readonly filtersService = inject(DashboardFiltersService);

    readonly resource = rxResource({
        params: () => ({ filters: this.filtersService.filters(), refresh: this.filtersService.refreshCount() }),
        stream: ({ params: { filters } }) =>
            forkJoin({
                current: this.api.getStats<DashboardStats>(filters, filters.unit),
                previous: this.api.getStats<DashboardStats>(toPreviousRange(filters), filters.unit),
            }),
    });
}
