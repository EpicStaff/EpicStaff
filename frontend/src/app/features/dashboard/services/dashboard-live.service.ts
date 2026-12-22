import { DOCUMENT } from '@angular/common';
import { computed, inject, Injectable } from '@angular/core';
import { rxResource, takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { filter, fromEvent, interval, merge } from 'rxjs';

import { DashboardApiService } from './dashboard-api.service';

const POLL_INTERVAL_MS = 30_000;

@Injectable()
export class DashboardLiveService {
    private readonly api = inject(DashboardApiService);
    private readonly document = inject(DOCUMENT);

    private readonly resource = rxResource({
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
