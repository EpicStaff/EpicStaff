import { Dialog } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import { MultiSelectComponent, MultiSelectTriggerDirective } from '@shared/components';
import { formatCostUsd, formatTokens } from '@shared/utils';

import {
    TokenUsageColumnKey,
    tokenUsageColumnKeys,
    tokenUsageColumnLabel,
    TokenUsageKind,
} from '../../constants/dashboard-token-usage-columns';
import { DashboardCardColumnsService } from '../../services/dashboard-card-columns.service';
import { DashboardRange } from '../../utils/dashboard-range.util';
import { DashboardTokenUsageRow } from '../../utils/dashboard-token-usage.util';
import { TokenUsageDialogComponent, TokenUsageDialogData } from '../token-usage-dialog/token-usage-dialog.component';

@Component({
    selector: 'app-token-usage-card',
    imports: [MatTooltip, MultiSelectComponent, MultiSelectTriggerDirective, RouterLink],
    templateUrl: './token-usage-card.component.html',
    styleUrls: ['./token-usage-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class TokenUsageCardComponent {
    readonly kind = input.required<TokenUsageKind>();
    readonly title = input.required<string>();
    readonly icon = input.required<string>();
    readonly caption = input('');
    readonly rows = input.required<DashboardTokenUsageRow[]>();
    readonly count = input.required<number>();
    readonly periodTotal = input.required<number>();
    readonly range = input.required<DashboardRange>();
    private readonly dialog = inject(Dialog);
    protected readonly cardColumns = inject(DashboardCardColumnsService);

    protected readonly columnItems = computed(() =>
        tokenUsageColumnKeys(this.kind()).map((key) => ({ name: tokenUsageColumnLabel(key, this.kind()), value: key }))
    );

    protected readonly columns = computed(() =>
        this.cardColumns.columns()[this.kind()].map((key) => ({
            key,
            label: tokenUsageColumnLabel(key, this.kind()),
            numeric: key !== 'kind' && key !== 'share',
        }))
    );

    protected readonly formatTokens = formatTokens;
    protected readonly formatCost = (cost: string) => formatCostUsd(Number(cost));

    protected share(tokens: number): number {
        return this.periodTotal() ? (tokens / this.periodTotal()) * 100 : 0;
    }

    protected tokenCount(row: DashboardTokenUsageRow, key: TokenUsageColumnKey): number {
        return row.tokens[key as 'prompt' | 'completion' | 'cached' | 'total'];
    }

    protected openAll(): void {
        this.dialog.open<void, TokenUsageDialogData>(TokenUsageDialogComponent, {
            width: 'calc(100vw - 2rem)',
            height: 'calc(100vh - 2rem)',
            maxWidth: '100vw',
            data: { kind: this.kind(), range: this.range(), periodTotal: this.periodTotal() },
        });
    }
}
