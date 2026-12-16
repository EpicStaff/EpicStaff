import { computed, inject, Injectable, signal } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRoute, ParamMap, Router } from '@angular/router';

import { DashboardFilters, DEFAULT_DASHBOARD_DAYS } from '../models/dashboard-filters.model';
import {
    DashboardRange,
    isPermittedDate,
    lastDays,
    parseIsoDate,
    toIsoDate,
    toPeriodUnit,
} from '../utils/dashboard-range.util';

@Injectable()
export class DashboardFiltersService {
    private readonly router = inject(Router);
    private readonly queryParams = toSignal(inject(ActivatedRoute).queryParamMap, { requireSync: true });

    readonly filters = computed(() => parseFilters(this.queryParams()));
    readonly refreshCount = signal(0);

    setRange({ from, to }: DashboardRange): void {
        void this.router.navigate([], {
            queryParams: { from: toIsoDate(from), to: toIsoDate(to) },
            queryParamsHandling: 'merge',
            replaceUrl: true,
        });
    }

    refresh(): void {
        this.refreshCount.update((count) => count + 1);
    }
}

function parseFilters(params: ParamMap): DashboardFilters {
    const from = parseIsoDate(params.get('from'));
    const to = parseIsoDate(params.get('to'));
    const range =
        from && to && from <= to && isPermittedDate(from) && isPermittedDate(to)
            ? { from, to }
            : lastDays(DEFAULT_DASHBOARD_DAYS);
    return { ...range, unit: toPeriodUnit(range) };
}
