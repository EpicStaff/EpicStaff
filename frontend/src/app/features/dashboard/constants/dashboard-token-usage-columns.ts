export type TokenUsageKind = 'flow' | 'source';

export type TokenUsageColumnKey =
    | 'kind'
    | 'sessions'
    | 'prompt'
    | 'completion'
    | 'cached'
    | 'share'
    | 'total'
    | 'cost_usd';

const COLUMN_LABELS: Record<TokenUsageColumnKey, string> = {
    kind: 'Type',
    sessions: 'Sessions',
    prompt: 'Input',
    completion: 'Output',
    cached: 'Cached input',
    share: 'Share',
    total: 'Tokens',
    cost_usd: 'Cost',
};

const COLUMN_KEYS = Object.keys(COLUMN_LABELS) as TokenUsageColumnKey[];

export const DEFAULT_TOKEN_USAGE_CARD_COLUMNS: TokenUsageColumnKey[] = ['share', 'total', 'cost_usd'];

export function tokenUsageColumnKeys(kind: TokenUsageKind): TokenUsageColumnKey[] {
    return kind === 'flow' ? COLUMN_KEYS.filter((key) => key !== 'kind') : COLUMN_KEYS;
}

export function tokenUsageColumnLabel(key: TokenUsageColumnKey, kind: TokenUsageKind): string {
    return key === 'sessions' && kind === 'flow' ? 'Runs' : COLUMN_LABELS[key];
}
