import { DIALOG_DATA } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { AppTableCellDirective, AppTableColumnDef, AppTableComponent, TableRow } from '@shared/components';

import { DashboardFlowStats } from '../../models/dashboard-stats.model';
import { durationScale, formatDuration } from '../../utils/dashboard-duration.util';
import { DashboardDialogComponent } from '../dashboard-dialog/dashboard-dialog.component';
import { FlowDurationBarComponent } from '../flow-duration-bar/flow-duration-bar.component';

export interface FlowDurationDialogData {
    flows: DashboardFlowStats[];
}

type FlowSortKey = 'runs' | 'success_rate' | 'avg_seconds' | 'p95_seconds';

@Component({
    selector: 'app-flow-duration-dialog',
    imports: [AppTableComponent, AppTableCellDirective, DashboardDialogComponent, FlowDurationBarComponent],
    templateUrl: './flow-duration-dialog.component.html',
    styleUrls: ['./flow-duration-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class FlowDurationDialogComponent {
    private readonly flows = inject<FlowDurationDialogData>(DIALOG_DATA).flows;
    private readonly flowFilterItems = [...new Set(this.flows.map((flow) => flow.graph_name))]
        .sort()
        .map((name) => ({ name, value: name }));

    protected readonly formatDuration = formatDuration;
    protected readonly scale = durationScale(this.flows);
    protected readonly sort = signal<{ key: FlowSortKey; descending: boolean }>({ key: 'runs', descending: true });

    protected readonly rows = computed<TableRow[]>(() => {
        const { key, descending } = this.sort();
        return [...this.flows]
            .sort((a, b) => (descending ? b[key] - a[key] : a[key] - b[key]))
            .map((flow) => ({ id: flow.graph_id, ...flow }));
    });

    protected readonly columns = computed<AppTableColumnDef[]>(() => [
        { key: 'graph_name', label: 'Flow', width: 'minmax(220px, 2fr)', filterItems: this.flowFilterItems },
        this.sortableColumn('runs', 'Runs', '110px'),
        this.sortableColumn('success_rate', 'Success', '120px'),
        { ...this.sortableColumn('avg_seconds', 'Avg duration', 'minmax(240px, 2fr)'), align: 'start' },
        this.sortableColumn('p95_seconds', 'p95', '110px'),
    ]);

    protected onSort({ key }: { key: string }): void {
        this.sort.update((current) =>
            current.key === key
                ? { key: current.key, descending: !current.descending }
                : { key: key as FlowSortKey, descending: true }
        );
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
