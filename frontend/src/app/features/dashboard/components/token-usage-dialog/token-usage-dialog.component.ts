import { DIALOG_DATA } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject, linkedSignal, signal } from '@angular/core';
import { rxResource } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import {
    AppTableCellDirective,
    AppTableColumnDef,
    AppTableComponent,
    FetchErrorStateComponent,
    TableRow,
} from '@shared/components';
import { formatCostUsd, formatTokens } from '@shared/utils';
import { map, Observable } from 'rxjs';

import { DASHBOARD_SOURCE_KINDS } from '../../constants/dashboard-source-kinds';
import { DashboardRunType } from '../../models/dashboard-filters.model';
import { DashboardApiService } from '../../services/dashboard-api.service';
import { DashboardRange } from '../../utils/dashboard-range.util';
import { DashboardTokenUsageRow, flowUsageRow, sourceUsageRow } from '../../utils/dashboard-token-usage.util';
import { DashboardDialogComponent } from '../dashboard-dialog/dashboard-dialog.component';

export type TokenUsageKind = 'flow' | 'source';

export interface TokenUsageDialogData {
    kind: TokenUsageKind;
    range: DashboardRange;
    periodTotal: number;
}

interface TokenUsagePage {
    count: number;
    rows: DashboardTokenUsageRow[];
    filterItems: { name: string; value: string | number }[];
}

type TokenSortKey = 'sessions' | 'total' | 'cost_usd';

const PAGE_SIZE = 20;

const SOURCE_KIND_FILTER_ITEMS = Object.entries(DASHBOARD_SOURCE_KINDS).map(([value, kind]) => ({
    name: kind.label,
    value,
}));

@Component({
    selector: 'app-token-usage-dialog',
    imports: [AppTableComponent, AppTableCellDirective, DashboardDialogComponent, FetchErrorStateComponent, RouterLink],
    templateUrl: './token-usage-dialog.component.html',
    styleUrls: ['./token-usage-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TokenUsageDialogComponent {
    protected readonly data = inject<TokenUsageDialogData>(DIALOG_DATA);
    private readonly api = inject(DashboardApiService);

    protected readonly pageSize = PAGE_SIZE;
    protected readonly page = signal(1);
    protected readonly sort = signal<{ key: TokenSortKey; descending: boolean }>({ key: 'total', descending: true });
    private readonly filter = signal<string[]>([]);

    protected readonly resource = rxResource({
        params: () => ({
            ordering: (this.sort().descending ? '-' : '') + this.sort().key,
            filter: this.filter(),
            offset: (this.page() - 1) * PAGE_SIZE,
        }),
        stream: ({ params }) => this.load(params),
    });

    protected readonly lastPage = linkedSignal<TokenUsagePage | undefined, TokenUsagePage | null>({
        source: () => (this.resource.hasValue() ? this.resource.value() : undefined),
        computation: (page, previous) => page ?? previous?.value ?? null,
    });

    protected readonly count = computed(() => this.lastPage()?.count ?? null);

    protected readonly rows = computed<TableRow[]>(() =>
        (this.lastPage()?.rows ?? []).map(({ tokens, ...row }) => ({
            ...row,
            prompt: formatTokens(tokens.prompt),
            completion: formatTokens(tokens.completion),
            cached: formatTokens(tokens.cached),
            total: formatTokens(tokens.total),
            share: this.data.periodTotal ? ((tokens.total / this.data.periodTotal) * 100).toFixed(1) : '0',
            cost_usd: formatCostUsd(Number(tokens.cost_usd)),
            unknownCost: tokens.unknown_cost_count,
        }))
    );

    protected readonly columns = computed<AppTableColumnDef[]>(() => {
        const isFlow = this.data.kind === 'flow';
        const filterItems = this.lastPage()?.filterItems ?? [];
        const nameFilter = isFlow ? { filterItems, filterSearchable: true, filterServerSide: true } : {};
        const kindColumn: AppTableColumnDef[] = isFlow
            ? []
            : [{ key: 'kind', label: 'Type', width: '150px', filterItems, filterServerSide: true }];
        return [
            { key: 'name', label: isFlow ? 'Flow' : 'Source', width: 'minmax(220px, 2fr)', ...nameFilter },
            ...kindColumn,
            this.sortableColumn('sessions', isFlow ? 'Runs' : 'Sessions', '110px'),
            { key: 'prompt', label: 'Input', width: '120px', align: 'end' },
            { key: 'completion', label: 'Output', width: '120px', align: 'end' },
            { key: 'cached', label: 'Cached input', width: '130px', align: 'end' },
            this.sortableColumn('total', 'Tokens', '130px'),
            { key: 'share', label: 'Share', width: '90px', align: 'end' },
            this.sortableColumn('cost_usd', 'Cost', '110px'),
        ];
    });

    protected onSort({ key }: { key: string }): void {
        this.sort.update((current) =>
            current.key === key
                ? { key: current.key, descending: !current.descending }
                : { key: key as TokenSortKey, descending: true }
        );
        this.page.set(1);
    }

    protected onFilterChange({ values }: { key: string; values: unknown[] }): void {
        this.filter.set(values.map(String));
        this.page.set(1);
    }

    private load({
        ordering,
        filter,
        offset,
    }: {
        ordering: string;
        filter: string[];
        offset: number;
    }): Observable<TokenUsagePage> {
        const { kind, range } = this.data;
        if (kind === 'flow') {
            return this.api
                .getFlows({
                    range,
                    runType: DashboardRunType.All,
                    ordering: ordering.replace('sessions', 'runs'),
                    graphIds: filter.map(Number),
                    limit: PAGE_SIZE,
                    offset,
                })
                .pipe(
                    map((page) => ({
                        count: page.count,
                        rows: page.results.map(flowUsageRow),
                        filterItems: page.flows.map((flow) => ({ name: flow.graph_name, value: flow.graph_id })),
                    }))
                );
        }
        return this.api.getSources({ range, ordering, sourceKinds: filter, limit: PAGE_SIZE, offset }).pipe(
            map((page) => ({
                count: page.count,
                rows: page.results.map(sourceUsageRow),
                filterItems: SOURCE_KIND_FILTER_ITEMS,
            }))
        );
    }

    private sortableColumn(key: TokenSortKey, label: string, width: string): AppTableColumnDef {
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
