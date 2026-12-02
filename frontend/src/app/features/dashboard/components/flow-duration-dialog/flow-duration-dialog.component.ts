import { DIALOG_DATA } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject, linkedSignal, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import {
    AppTableCellDirective,
    AppTableColumnDef,
    AppTableComponent,
    FetchErrorStateComponent,
    PaginationControlsComponent,
    TableRow,
} from '@shared/components';

import { DashboardRunType } from '../../models/dashboard-filters.model';
import { DashboardFlowsPage } from '../../models/dashboard-stats.model';
import { DashboardApiService } from '../../services/dashboard-api.service';
import { DashboardRange } from '../../utils/dashboard-range.util';
import { DashboardDialogComponent } from '../dashboard-dialog/dashboard-dialog.component';
import { FlowDurationBarComponent } from '../flow-duration-bar/flow-duration-bar.component';

export interface FlowDurationDialogData {
    range: DashboardRange;
    runType: DashboardRunType;
}

type FlowSortKey = 'runs' | 'success_rate' | 'avg_seconds';

const PAGE_SIZE = 20;

@Component({
    selector: 'app-flow-duration-dialog',
    imports: [
        AppTableComponent,
        AppTableCellDirective,
        DashboardDialogComponent,
        FetchErrorStateComponent,
        FlowDurationBarComponent,
        PaginationControlsComponent,
    ],
    templateUrl: './flow-duration-dialog.component.html',
    styleUrls: ['./flow-duration-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowDurationDialogComponent {
    private readonly data = inject<FlowDurationDialogData>(DIALOG_DATA);
    private readonly api = inject(DashboardApiService);

    protected readonly pageSize = PAGE_SIZE;
    protected readonly page = signal(1);
    protected readonly sort = signal<{ key: FlowSortKey; descending: boolean }>({ key: 'runs', descending: true });
    private readonly graphIds = signal<number[]>([]);

    protected readonly resource = rxResource({
        params: () => ({
            ...this.data,
            ordering: (this.sort().descending ? '-' : '') + this.sort().key,
            graphIds: this.graphIds(),
            limit: PAGE_SIZE,
            offset: (this.page() - 1) * PAGE_SIZE,
        }),
        stream: ({ params }) => this.api.getFlows(params),
    });

    protected readonly lastPage = linkedSignal<DashboardFlowsPage | undefined, DashboardFlowsPage | null>({
        source: () => (this.resource.hasValue() ? this.resource.value() : undefined),
        computation: (page, previous) => page ?? previous?.value ?? null,
    });

    protected readonly count = computed(() => this.lastPage()?.count ?? null);
    protected readonly scale = computed(() => Math.max(1, this.lastPage()?.max_avg_seconds ?? 0));

    protected readonly rows = computed<TableRow[]>(() =>
        (this.lastPage()?.results ?? []).map((flow) => ({ id: flow.graph_id, ...flow }))
    );

    protected readonly columns = computed<AppTableColumnDef[]>(() => [
        {
            key: 'graph_name',
            label: 'Flow',
            width: 'minmax(220px, 2fr)',
            filterItems: (this.lastPage()?.flows ?? []).map((flow) => ({
                name: flow.graph_name,
                value: flow.graph_id,
            })),
            filterSearchable: true,
            filterServerSide: true,
        },
        this.sortableColumn('runs', 'Runs', '110px'),
        this.sortableColumn('success_rate', 'Success', '120px'),
        { ...this.sortableColumn('avg_seconds', 'Avg duration', 'minmax(240px, 2fr)'), align: 'start' },
    ]);

    protected onSort({ key }: { key: string }): void {
        this.sort.update((current) =>
            current.key === key
                ? { key: current.key, descending: !current.descending }
                : { key: key as FlowSortKey, descending: true }
        );
        this.page.set(1);
    }

    protected onFilterChange({ values }: { key: string; values: unknown[] }): void {
        this.graphIds.set(values.map(Number));
        this.page.set(1);
    }

    private sortableColumn(key: FlowSortKey, label: string, width: string): AppTableColumnDef {
        const { key: sortKey, descending } = this.sort();
        const active = sortKey === key;
        return {
            key,
            label,
            width,
            align: 'end',
            headerIcon: active ? (descending ? 'arrow-down' : 'arrow-up') : 'arrow-up-down',
            headerIconActive: active,
            sortDirection: active ? (descending ? 'descending' : 'ascending') : undefined,
        };
    }
}
