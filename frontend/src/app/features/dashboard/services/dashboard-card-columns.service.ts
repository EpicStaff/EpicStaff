import { Injectable, signal } from '@angular/core';

import {
    DEFAULT_TOKEN_USAGE_CARD_COLUMNS,
    TokenUsageColumnKey,
    tokenUsageColumnKeys,
    TokenUsageKind,
} from '../constants/dashboard-token-usage-columns';

const STORAGE_KEY_PREFIX = 'dashboard-token-usage-card-columns';

@Injectable({ providedIn: 'root' })
export class DashboardCardColumnsService {
    private readonly state = signal<Record<TokenUsageKind, TokenUsageColumnKey[]>>({
        flow: readColumns('flow'),
        source: readColumns('source'),
    });

    readonly columns = this.state.asReadonly();

    set(kind: TokenUsageKind, keys: unknown[]): void {
        const columns = tokenUsageColumnKeys(kind).filter((key) => keys.includes(key));
        this.state.update((current) => ({ ...current, [kind]: columns }));
        try {
            localStorage.setItem(`${STORAGE_KEY_PREFIX}:${kind}`, JSON.stringify(columns));
        } catch {
            return;
        }
    }
}

function readColumns(kind: TokenUsageKind): TokenUsageColumnKey[] {
    try {
        const stored: unknown = JSON.parse(localStorage.getItem(`${STORAGE_KEY_PREFIX}:${kind}`) ?? 'null');
        return Array.isArray(stored)
            ? tokenUsageColumnKeys(kind).filter((key) => stored.includes(key))
            : DEFAULT_TOKEN_USAGE_CARD_COLUMNS;
    } catch {
        return DEFAULT_TOKEN_USAGE_CARD_COLUMNS;
    }
}
