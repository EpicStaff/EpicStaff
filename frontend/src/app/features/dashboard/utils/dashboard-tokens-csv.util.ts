import { DASHBOARD_RAG_TYPES, knowledgeTokens } from '../constants/dashboard-rag-types';
import { DashboardCsvSection } from '../models/dashboard-export.model';
import { DashboardKnowledgeUsage } from '../models/dashboard-report.model';
import { DashboardStats } from '../models/dashboard-stats.model';
import { DashboardRange, toIsoDate } from './dashboard-range.util';
import { DashboardTokenUsageRow, sumTokens } from './dashboard-token-usage.util';

export interface DashboardTokensCsvData {
    stats: DashboardStats;
    range: DashboardRange;
    flows: DashboardTokenUsageRow[];
    sources: DashboardTokenUsageRow[];
    knowledge: DashboardKnowledgeUsage[];
}

const USAGE_HEADER = ['Sessions', 'Prompt', 'Completion', 'Cached', 'Total', 'Cost USD', 'Sessions without price'];

export function toTokensCsv({
    stats,
    range,
    flows,
    sources,
    knowledge,
}: DashboardTokensCsvData): DashboardCsvSection[] {
    const sums = sumTokens(stats);
    return [
        {
            title: 'Summary',
            header: ['Metric', 'Value'],
            rows: [
                ['From', toIsoDate(range.from)],
                ['To', toIsoDate(range.to)],
                ['Total tokens', sums.total],
                ['Prompt tokens', sums.prompt],
                ['Completion tokens', sums.completion],
                ['Cached prompt tokens', sums.cached],
                ['Estimated cost USD', sums.cost.toFixed(6)],
                ['Sessions without price', sums.unknownCost],
            ],
        },
        {
            title: 'Tokens over time',
            header: ['Period', 'Prompt', 'Completion', 'Cached', 'Total', 'Cost USD'],
            rows: stats.periods.map(({ period, tokens }) => [
                period,
                tokens.prompt,
                tokens.completion,
                tokens.cached,
                tokens.total,
                tokens.cost_usd,
            ]),
        },
        { title: 'Usage by flow', header: ['Flow', ...USAGE_HEADER], rows: flows.map(usageCells) },
        { title: 'Usage by source', header: ['Source', 'Type', ...USAGE_HEADER], rows: sources.map(sourceCells) },
        {
            title: 'Knowledge indexing (all time)',
            header: ['RAG type', 'Collections', 'Tokens', 'Cost USD', 'Collections without price'],
            rows: knowledge.map((usage) => [
                DASHBOARD_RAG_TYPES[usage.rag_type].label,
                usage.collections,
                knowledgeTokens(usage),
                usage.cost_usd,
                usage.unknown_cost_count,
            ]),
        },
    ];
}

function usageCells({ name, sessions, tokens }: DashboardTokenUsageRow) {
    return [
        name,
        sessions,
        tokens.prompt,
        tokens.completion,
        tokens.cached,
        tokens.total,
        tokens.cost_usd,
        tokens.unknown_cost_count,
    ];
}

function sourceCells(row: DashboardTokenUsageRow) {
    const [name, ...rest] = usageCells(row);
    return [name, row.kind, ...rest];
}
