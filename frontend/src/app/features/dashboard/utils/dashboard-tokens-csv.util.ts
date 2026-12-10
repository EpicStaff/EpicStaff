import { CsvCell } from '@shared/utils';

import { DASHBOARD_RAG_TYPES, llmTokens } from '../constants/dashboard-rag-types';
import { TokenUsageColumnKey, tokenUsageColumnLabel, TokenUsageKind } from '../constants/dashboard-token-usage-columns';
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
    flowColumns: TokenUsageColumnKey[];
    sourceColumns: TokenUsageColumnKey[];
    periodTotal: number;
    knowledge: DashboardKnowledgeUsage[];
}

const CSV_LABELS: Partial<Record<TokenUsageColumnKey, string>> = { share: 'Share %', cost_usd: 'Cost USD' };

export function toTokensCsv({
    stats,
    range,
    flows,
    sources,
    flowColumns,
    sourceColumns,
    periodTotal,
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
                ['Input tokens', sums.prompt],
                ['Output tokens', sums.completion],
                ['Cached input tokens', sums.cached],
                ['Estimated cost USD', sums.cost.toFixed(6)],
                ['Sessions without price', sums.unknownCost],
            ],
        },
        {
            title: 'Tokens over time',
            header: ['Period', 'Input', 'Output', 'Cached input', 'Total', 'Cost USD'],
            rows: stats.periods.map(({ period, tokens }) => [
                period,
                tokens.prompt,
                tokens.completion,
                tokens.cached,
                tokens.total,
                tokens.cost_usd,
            ]),
        },
        { title: 'Usage by flow', ...usageSection('flow', flows, flowColumns, periodTotal) },
        { title: 'Usage by source', ...usageSection('source', sources, sourceColumns, periodTotal) },
        {
            title: 'Knowledge indexing (all time)',
            header: [
                'RAG type',
                'Collections',
                'LLM tokens',
                'Embedding tokens',
                'Cost USD',
                'Collections without price',
            ],
            rows: knowledge.map((usage) => [
                DASHBOARD_RAG_TYPES[usage.rag_type].label,
                usage.collections,
                llmTokens(usage),
                usage.embedding_tokens,
                usage.cost_usd,
                usage.unknown_cost_count,
            ]),
        },
    ];
}

function usageSection(
    kind: TokenUsageKind,
    rows: DashboardTokenUsageRow[],
    columns: TokenUsageColumnKey[],
    periodTotal: number
): Pick<DashboardCsvSection, 'header' | 'rows'> {
    const withPrice = columns.includes('cost_usd');
    return {
        header: [
            kind === 'flow' ? 'Flow' : 'Source',
            ...columns.map((key) => CSV_LABELS[key] ?? tokenUsageColumnLabel(key, kind)),
            ...(withPrice ? ['Sessions without price'] : []),
        ],
        rows: rows.map((row) => [
            row.name,
            ...columns.map((key) => usageCell(row, key, periodTotal)),
            ...(withPrice ? [row.tokens.unknown_cost_count] : []),
        ]),
    };
}

function usageCell(row: DashboardTokenUsageRow, key: TokenUsageColumnKey, periodTotal: number): CsvCell {
    switch (key) {
        case 'kind':
            return row.kind;
        case 'sessions':
            return row.sessions;
        case 'share':
            return periodTotal ? ((row.tokens.total / periodTotal) * 100).toFixed(1) : '0';
        default:
            return row.tokens[key];
    }
}
