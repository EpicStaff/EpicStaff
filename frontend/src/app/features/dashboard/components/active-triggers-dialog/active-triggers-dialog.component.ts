import { ChangeDetectionStrategy, Component, computed, inject, linkedSignal, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import {
    AppTableCellDirective,
    AppTableColumnDef,
    AppTableComponent,
    FetchErrorStateComponent,
    StatusBadgeComponent,
    TableRow,
} from '@shared/components';
import { formatInZone, getRelativeTime } from '@shared/utils';

import { UserPreferencesService } from '../../../../services/auth/user-preferences.service';
import { DASHBOARD_TRIGGER_TYPES } from '../../constants/dashboard-trigger-types';
import { DashboardActiveTriggersPage, DashboardTriggerType } from '../../models/dashboard-report.model';
import { DashboardApiService } from '../../services/dashboard-api.service';
import { DashboardDialogComponent } from '../dashboard-dialog/dashboard-dialog.component';

const PAGE_SIZE = 20;

const TYPE_FILTER_ITEMS = Object.entries(DASHBOARD_TRIGGER_TYPES).map(([value, type]) => ({
    name: type.label,
    value,
}));

@Component({
    selector: 'app-active-triggers-dialog',
    imports: [
        AppTableComponent,
        AppTableCellDirective,
        DashboardDialogComponent,
        FetchErrorStateComponent,
        RouterLink,
        StatusBadgeComponent,
    ],
    templateUrl: './active-triggers-dialog.component.html',
    styleUrls: ['./active-triggers-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActiveTriggersDialogComponent {
    private readonly api = inject(DashboardApiService);
    private readonly displayZone = inject(UserPreferencesService).displayZone;

    protected readonly pageSize = PAGE_SIZE;
    protected readonly page = signal(1);
    private readonly triggerTypes = signal<DashboardTriggerType[]>([]);
    private readonly graphIds = signal<number[]>([]);

    protected readonly resource = rxResource({
        params: () => ({
            limit: PAGE_SIZE,
            offset: (this.page() - 1) * PAGE_SIZE,
            triggerTypes: this.triggerTypes(),
            graphIds: this.graphIds(),
        }),
        stream: ({ params }) => this.api.getActiveTriggers(params),
    });

    protected readonly lastPage = linkedSignal<
        DashboardActiveTriggersPage | undefined,
        DashboardActiveTriggersPage | null
    >({
        source: () => (this.resource.hasValue() ? this.resource.value() : undefined),
        computation: (page, previous) => page ?? previous?.value ?? null,
    });

    protected readonly count = computed(() => this.lastPage()?.count ?? null);

    protected readonly rows = computed<TableRow[]>(() =>
        (this.lastPage()?.results ?? []).map((trigger) => {
            const type = DASHBOARD_TRIGGER_TYPES[trigger.trigger_type];
            return {
                id: `${trigger.trigger_type}-${trigger.node_id}`,
                type: trigger.trigger_type,
                icon: type.icon,
                label: type.label,
                flow: trigger.graph_name,
                graphId: trigger.graph_id,
                when: trigger.next_run_at
                    ? formatInZone(trigger.next_run_at, 'dd.MM.yyyy, HH:mm', 'en-US', this.displayZone())
                    : getRelativeTime(trigger.last_event_at),
                status: type.status,
            };
        })
    );

    protected readonly columns = computed<AppTableColumnDef[]>(() => [
        {
            key: 'type',
            label: 'Trigger',
            width: 'minmax(180px, 1fr)',
            filterItems: TYPE_FILTER_ITEMS,
            filterServerSide: true,
        },
        {
            key: 'flow',
            label: 'Flow',
            width: 'minmax(220px, 2fr)',
            filterItems: (this.lastPage()?.flows ?? []).map((flow) => ({
                name: flow.graph_name,
                value: flow.graph_id,
            })),
            filterSearchable: true,
            filterServerSide: true,
        },
        { key: 'when', label: 'Next run / last event', width: 'minmax(180px, 1fr)' },
        { key: 'status', label: 'Status', width: 'minmax(160px, 1fr)' },
    ]);

    protected onFilterChange({ key, values }: { key: string; values: unknown[] }): void {
        if (key === 'type') {
            this.triggerTypes.set(values as DashboardTriggerType[]);
        } else if (key === 'flow') {
            this.graphIds.set(values.map(Number));
        }
        this.page.set(1);
    }

    protected statusLabel(row: TableRow): string {
        return String(row['status']);
    }
}
