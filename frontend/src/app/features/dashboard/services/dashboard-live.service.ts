import { DOCUMENT } from '@angular/common';
import { computed, inject, Injectable } from '@angular/core';
import { rxResource, takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { filter, fromEvent, interval, merge } from 'rxjs';

import { DashboardApiService } from './dashboard-api.service';
import { DashboardFiltersService } from './dashboard-filters.service';

const POLL_INTERVAL_MS = 30_000;

@Injectable()
export class DashboardLiveService {
    private readonly api = inject(DashboardApiService);
    private readonly document = inject(DOCUMENT);
    private readonly filtersService = inject(DashboardFiltersService);

    private readonly resource = rxResource({
        params: () => this.filtersService.refreshCount(),
        stream: () => this.api.getLive(),
    });

    readonly live = computed(() => (this.resource.hasValue() ? this.resource.value() : null));

    constructor() {
        merge(interval(POLL_INTERVAL_MS), fromEvent(this.document, 'visibilitychange'))
            .pipe(
                filter(() => this.document.visibilityState === 'visible'),
                takeUntilDestroyed()
            )
            .subscribe(() => this.resource.reload());
    }
}
