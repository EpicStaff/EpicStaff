import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { formatCostUsd, formatTokens } from '@shared/utils';

import { DASHBOARD_RAG_TYPES, knowledgeTokens } from '../../constants/dashboard-rag-types';
import { DashboardKnowledgeUsage } from '../../models/dashboard-report.model';

@Component({
    selector: 'app-knowledge-usage-card',
    templateUrl: './knowledge-usage-card.component.html',
    styleUrls: ['./knowledge-usage-card.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class KnowledgeUsageCardComponent {
    readonly usage = input.required<DashboardKnowledgeUsage[]>();

    protected readonly ragTypes = DASHBOARD_RAG_TYPES;
    protected readonly knowledgeTokens = knowledgeTokens;
    protected readonly formatTokens = formatTokens;
    protected readonly formatCost = (cost: string) => formatCostUsd(Number(cost));
}
