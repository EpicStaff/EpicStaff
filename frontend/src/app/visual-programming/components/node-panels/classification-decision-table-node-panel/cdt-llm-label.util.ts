import { DecisionConfig } from '@shared/models';
import { BinnedModelConfigKind } from '@shared/services';

import { PromptConfig } from '../../../core/models/classification-decision-table.model';
import { CDT_DEFAULT_LLM_LABEL, CDT_NO_DECISION_CONFIG_LABEL } from './cdt.constants';

/** Names a config in the recycle bin, which no list of configs has; null for any other id. */
export type BinnedConfigNaming = (kind: BinnedModelConfigKind, id: number | null | undefined) => string | null;

/**
 * Resolves the display label for an LLM config id.
 *
 * Returns the matching `label` from `options` when found, what `nameBinned` calls it while it is in the recycle bin,
 * or `CDT_DEFAULT_LLM_LABEL` when `llmId` is null/undefined or is neither.
 */
export function resolveLlmLabel(
    llmId: number | null | undefined,
    options: ReadonlyArray<{ id: number; label: string }>,
    nameBinned: BinnedConfigNaming = () => null
): string {
    if (llmId == null) {
        return CDT_DEFAULT_LLM_LABEL;
    }
    const found = options.find((l) => l.id === llmId);
    return found?.label ?? nameBinned('llm', llmId) ?? CDT_DEFAULT_LLM_LABEL;
}

/**
 * Resolves the model label of a prompt entry: the decision config's name for a
 * decision model entry (`CDT_NO_DECISION_CONFIG_LABEL` when none is set or it no
 * longer exists), the LLM label otherwise. A config in the recycle bin is named by `nameBinned`.
 */
export function resolvePromptModelLabel(
    prompt: PromptConfig,
    llmOptions: ReadonlyArray<{ id: number; label: string }>,
    decisionConfigs: ReadonlyArray<DecisionConfig>,
    nameBinned: BinnedConfigNaming = () => null
): string {
    if (prompt.kind !== 'decision') {
        return resolveLlmLabel(prompt.llm_config, llmOptions, nameBinned);
    }
    const config = decisionConfigs.find((candidate) => candidate.id === prompt.decision_config);
    return config?.custom_name ?? nameBinned('decision', prompt.decision_config) ?? CDT_NO_DECISION_CONFIG_LABEL;
}
