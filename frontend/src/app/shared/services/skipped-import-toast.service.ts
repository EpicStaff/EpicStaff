import { inject, Injectable } from '@angular/core';
import { ENTITY_TYPE_LABELS } from '@shared/constants';

import { SkippedImportEntry } from '../../core/models/import-result.model';
import { ToastService } from '../../services/notifications';

const MAX_LISTED_ENTRIES = 5;
const TOAST_DURATION_MS = 15_000;

/** Short names for a one-line message, where the import dialogs' `ENTITY_TYPE_LABELS` spell the type out. */
const SHORT_ENTITY_TYPE_LABELS: Record<string, string> = {
    ...ENTITY_TYPE_LABELS,
    LLMConfig: 'LLM config',
    LLMModel: 'LLM model',
    EmbeddingConfig: 'Embedding config',
    EmbeddingModel: 'Embedding model',
    ElevenLabsRealtimeConfig: 'Voice config',
    GeminiRealtimeConfig: 'Voice config',
    OpenAIRealtimeConfig: 'Voice config',
};

/** Tells the user which entries of a file an import left out, and why. */
@Injectable({ providedIn: 'root' })
export class SkippedImportToastService {
    private readonly toastService = inject(ToastService);

    /** Shows one warning for the `skipped` list of an import response; nothing when it is empty or absent. */
    warnAboutSkipped(importResponse: unknown): void {
        const skipped = (importResponse as { skipped?: SkippedImportEntry[] } | null | undefined)?.skipped;
        if (!Array.isArray(skipped) || skipped.length === 0) return;

        const listed = skipped.slice(0, MAX_LISTED_ENTRIES).map(describeSkippedEntry).join(', ');
        const unlistedCount = skipped.length - MAX_LISTED_ENTRIES;
        const rest = unlistedCount > 0 ? ` and ${unlistedCount} more` : '';
        this.toastService.warning(`Not imported: ${listed}${rest}`, TOAST_DURATION_MS, 'bottom-right', {
            fullText: true,
        });
    }
}

function describeSkippedEntry(entry: SkippedImportEntry): string {
    const type = SHORT_ENTITY_TYPE_LABELS[entry.entity_type] ?? entry.entity_type;
    const name = entry.name ? ` "${entry.name}"` : '';
    return `${type}${name} (${describeSkipReason(entry)})`;
}

function describeSkipReason({ reason, provider_name }: SkippedImportEntry): string {
    switch (reason) {
        case 'provider_unavailable':
            return provider_name ? `provider "${provider_name}" is not available` : 'its provider is not available';
        case 'disabled':
            return 'its feature is turned off on this server';
        case 'unsupported':
            return 'no longer supported';
    }
}
