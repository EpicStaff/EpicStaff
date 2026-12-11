import { Dialog } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { formatCostUsd, formatTokens } from '@shared/utils';

import { DashboardRange } from '../../utils/dashboard-range.util';
import { DashboardTokenUsageRow } from '../../utils/dashboard-token-usage.util';
import {
    TokenUsageDialogComponent,
    TokenUsageDialogData,
    TokenUsageKind,
} from '../token-usage-dialog/token-usage-dialog.component';

@Component({
    selector: 'app-token-usage-card',
    imports: [RouterLink],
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

    protected readonly formatTokens = formatTokens;
    protected readonly formatCost = (cost: string) => formatCostUsd(Number(cost));

    protected share(tokens: number): number {
        return this.periodTotal() ? (tokens / this.periodTotal()) * 100 : 0;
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
