import {
    effectiveLlmConfigId,
    fromLlmConfigSelection,
    LlmConfigSelection,
    toLlmConfigSelection,
    USE_DEFAULT_CONFIG,
} from '@shared/models';

import { ClassificationDecisionTableData, PromptConfig } from '../models/classification-decision-table.model';

/** Shown on the disabled "Use Default Config" option while the organization has no default for the table. */
export const NO_CDT_DEFAULT_LLM_HINT =
    'No default Classification Decision Table LLM is set. Set one in Settings > AI Models.';

/** How a table stores its Default LLM: while the flag is on, `default_llm_config` is null. */
export type CdtDefaultLlmFields = Required<
    Pick<ClassificationDecisionTableData, 'default_llm_config' | 'use_default_llm_config'>
>;

type CdtDefaultLlmSource = Pick<ClassificationDecisionTableData, 'default_llm_config' | 'use_default_llm_config'>;

type CdtLlmReferences = CdtDefaultLlmSource & Pick<ClassificationDecisionTableData, 'fallback_llm_config' | 'prompts'>;

/** What a table's LLM references are checked against. */
export interface CdtLlmAvailability {
    /** The ids of the organization's LLM configs; null until they have loaded, so none counts as deleted yet. */
    configIds: ReadonlySet<number> | null;
    /** The organization's default config for the table; null when it has none, undefined until the defaults load. */
    orgDefaultConfigId: number | null | undefined;
}

/** The table's Default LLM as the model select holds it: a config id, `USE_DEFAULT_CONFIG` or none. */
export function cdtDefaultLlmSelection(table: CdtDefaultLlmSource): LlmConfigSelection {
    return toLlmConfigSelection({
        llm_config: table.default_llm_config ?? null,
        use_default_llm_config: table.use_default_llm_config ?? false,
    });
}

/** The stored fields of a Default LLM chosen in the model select. */
export function cdtDefaultLlmFields(selection: LlmConfigSelection): CdtDefaultLlmFields {
    const { llm_config, use_default_llm_config } = fromLlmConfigSelection(selection);
    return { default_llm_config: llm_config, use_default_llm_config };
}

/**
 * The Default LLM of a table the user creates (added on the canvas, converted from a decision table): it follows the
 * organization's default when there is one, and starts without a model otherwise. Sent explicitly, never left to
 * the server.
 */
export function newCdtDefaultLlmFields(orgDefaultConfigId: number | null): CdtDefaultLlmFields {
    return cdtDefaultLlmFields(orgDefaultConfigId != null ? USE_DEFAULT_CONFIG : null);
}

/**
 * The config a prompt without its own LLM runs with: the table's own Default LLM, or the organization's default
 * while the table follows it. `undefined` while that default is not known yet.
 */
export function cdtEffectiveDefaultLlmId(
    table: CdtDefaultLlmSource,
    orgDefaultConfigId: number | null | undefined
): number | null | undefined {
    const selection = cdtDefaultLlmSelection(table);
    if (selection === USE_DEFAULT_CONFIG && orgDefaultConfigId === undefined) return undefined;
    return effectiveLlmConfigId(selection, orgDefaultConfigId ?? null);
}

/**
 * Whether an LLM prompt of the table would run without a model, or the table names an LLM config that was deleted.
 * A prompt without its own LLM runs with the table's Default LLM, so it lacks a model only when the table has none
 * (including when it follows an organization that has no default). System One entries never use an LLM config.
 */
export function hasMissingCdtLlmConfig(table: CdtLlmReferences, availability: CdtLlmAvailability): boolean {
    const llmPrompts = Object.values(table.prompts ?? {}).filter(
        (prompt: PromptConfig) => prompt.kind !== 'system_one'
    );
    const defaultLlmId = cdtEffectiveDefaultLlmId(table, availability.orgDefaultConfigId);
    if (defaultLlmId === null && llmPrompts.some((prompt) => prompt.llm_config == null)) return true;

    const configIds = availability.configIds;
    if (!configIds) return false;
    // The organization's default is not checked: the server clears a default whose config is deleted.
    const referencedIds = [
        table.use_default_llm_config ? null : (table.default_llm_config ?? null),
        table.fallback_llm_config ?? null,
        ...llmPrompts.map((prompt) => prompt.llm_config),
    ];
    return referencedIds.some((configId) => configId != null && !configIds.has(configId));
}
