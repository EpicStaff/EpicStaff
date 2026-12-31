import {
    effectiveLlmConfigId,
    fromLlmConfigSelection,
    LlmConfigSelection,
    NodeType,
    toLlmConfigSelection,
    USE_DEFAULT_CONFIG,
} from '@shared/models';
import { BinnedModelConfigsService } from '@shared/services';

import { ClassificationDecisionTableData, PromptConfig } from '../models/classification-decision-table.model';
import { ClassificationDecisionTableNodeModel, NodeModel } from '../models/node.model';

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
    /** Whether an LLM config is in the recycle bin: it stays linked, so it is neither missing nor deleted. */
    isBinned: (configId: number) => boolean;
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
 * Whether an LLM prompt of the table would run without a model, or the table names an LLM config that was permanently
 * deleted. A prompt without its own LLM runs with the table's Default LLM, so it lacks a model only when the table has
 * none (including when it follows an organization that has no default). Decision model entries never use an LLM config.
 */
export function hasMissingCdtLlmConfig(table: CdtLlmReferences, availability: CdtLlmAvailability): boolean {
    const llmPrompts = llmPromptsOf(table);
    const defaultLlmId = cdtEffectiveDefaultLlmId(table, availability.orgDefaultConfigId);
    if (defaultLlmId === null && llmPrompts.some((prompt) => prompt.llm_config == null)) return true;

    const configIds = availability.configIds;
    if (!configIds) return false;
    // The organization's default is not checked: the server clears a default once its config is purged.
    return cdtLlmConfigIds(table, null).some(
        (configId) => !configIds.has(configId) && !availability.isBinned(configId)
    );
}

/**
 * The LLM configs the table names. The organization's default counts only when the table follows it and a prompt
 * without its own LLM runs with it.
 */
export function cdtLlmConfigIds(table: CdtLlmReferences, orgDefaultConfigId: number | null | undefined): number[] {
    const llmPrompts = llmPromptsOf(table);
    const followedDefaultId = llmPrompts.some((prompt) => prompt.llm_config == null) ? orgDefaultConfigId : null;
    return [
        table.use_default_llm_config ? followedDefaultId : table.default_llm_config,
        table.fallback_llm_config,
        ...llmPrompts.map((prompt) => prompt.llm_config),
    ].filter((configId): configId is number => configId != null);
}

/**
 * Empties a table's links to configs in the recycle bin, and stops it following an organization default that is there.
 * For a table the server takes as a new node (a copy, one undo brought back after its delete was saved), which it
 * refuses to link to a binned config. Mutates `data`: pass a clone. Returns whether it cleared anything.
 */
export function clearBinnedCdtConfigs(
    type: NodeType,
    data: NodeModel['data'] | null,
    binnedModelConfigs: Pick<BinnedModelConfigsService, 'nameOf'>,
    orgDefaultConfigId: number | null | undefined
): boolean {
    if (type !== NodeType.CLASSIFICATION_TABLE || !data) return false;

    const table = (data as ClassificationDecisionTableNodeModel['data']).table;
    if (!table) return false;

    let hasCleared = false;
    const isBinned = (kind: 'llm' | 'decision', configId: number | null | undefined): boolean => {
        const binned = binnedModelConfigs.nameOf(kind, configId) !== null;
        hasCleared ||= binned;
        return binned;
    };
    if (isBinned('llm', table.default_llm_config)) table.default_llm_config = null;
    if (isBinned('llm', table.fallback_llm_config)) table.fallback_llm_config = null;
    if (table.use_default_llm_config && isBinned('llm', orgDefaultConfigId)) table.use_default_llm_config = false;
    for (const prompt of Object.values(table.prompts ?? {})) {
        if (isBinned('llm', prompt.llm_config)) prompt.llm_config = null;
        if (isBinned('decision', prompt.decision_config)) prompt.decision_config = null;
    }
    return hasCleared;
}

function llmPromptsOf(table: CdtLlmReferences): PromptConfig[] {
    return Object.values(table.prompts ?? {}).filter((prompt) => prompt.kind !== 'decision');
}
