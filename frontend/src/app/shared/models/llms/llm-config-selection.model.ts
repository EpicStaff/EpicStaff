/** The form value meaning "follow the organization's current default config of this role". */
export const USE_DEFAULT_CONFIG = 'use-default';

/** Visible name of the option that follows the organization's default config. */
export const USE_DEFAULT_CONFIG_LABEL = 'Use Default';

/** Separates "Use Default" from the default's names where the text can't be styled apart. */
const DEFAULT_CONFIG_DETAIL_SEPARATOR = ' · ';

/**
 * The value of a model select that may follow the organization's default: a config id, the default
 * (`USE_DEFAULT_CONFIG`) or no config at all (`null`).
 */
export type LlmConfigSelection = number | typeof USE_DEFAULT_CONFIG | null;

/** How an entity that can follow the default stores its model: the flag set means `llm_config` is null. */
export interface DefaultableLlmConfig {
    llm_config: number | null;
    use_default_llm_config: boolean;
}

/** What a model select offers besides the configs: the default of one role, and why it can't be chosen without one. */
export interface DefaultConfigOption {
    /**
     * The organization's current default config of the role: its id, null when the organization has none, or
     * undefined when there is no single default to name (the defaults are loading or failed to load, or the option
     * covers several roles whose defaults differ). Only null disables the option and shows `unavailableHint`;
     * undefined keeps it selectable as plain "Use Default" and shows no hint.
     */
    configId: number | null | undefined;
    /** Shown on the disabled option while there is no default, e.g. where to set one (see `noDefaultConfigHint`). */
    unavailableHint: string;
}

export function toLlmConfigSelection(value: DefaultableLlmConfig): LlmConfigSelection {
    return value.use_default_llm_config ? USE_DEFAULT_CONFIG : value.llm_config;
}

export function fromLlmConfigSelection(selection: LlmConfigSelection): DefaultableLlmConfig {
    return selection === USE_DEFAULT_CONFIG
        ? { llm_config: null, use_default_llm_config: true }
        : { llm_config: selection, use_default_llm_config: false };
}

/** The config the selection runs with: the default's id when it follows the default, null when there is none. */
export function effectiveLlmConfigId(selection: LlmConfigSelection, defaultConfigId: number | null): number | null {
    return selection === USE_DEFAULT_CONFIG ? defaultConfigId : selection;
}

/** How a "Use Default" option names the default: the model it runs first, the config's own name second. */
export interface DefaultConfigNames {
    /** The default config's model; missing while unknown. */
    modelName?: string | null;
    /** The default config's own name (`custom_name`); missing while unknown. */
    configName?: string | null;
}

/**
 * The default's names, without brackets as a config row shows them: "model · config", only the name that is known, or
 * null while neither is. A select that can style text draws it in grey after "Use Default" (see `app-llm-model-selector`).
 */
export function defaultConfigDetail(names?: DefaultConfigNames | null): string | null {
    const modelName = names?.modelName || null;
    const configName = names?.configName || null;
    if (modelName && configName) return `${modelName}${DEFAULT_CONFIG_DETAIL_SEPARATOR}${configName}`;
    return modelName ?? configName;
}

/**
 * The "Use Default" option as plain text, for a native option or a tooltip: "Use Default · model · config", or
 * just "Use Default" while the default is unknown.
 */
export function useDefaultConfigLabel(names?: DefaultConfigNames | null): string {
    const detail = defaultConfigDetail(names);
    return detail ? `${USE_DEFAULT_CONFIG_LABEL}${DEFAULT_CONFIG_DETAIL_SEPARATOR}${detail}` : USE_DEFAULT_CONFIG_LABEL;
}

/** Where to set a default, shown while the organization has none for the role, e.g. `noDefaultConfigHint('Agent')`. */
export function noDefaultConfigHint(roleName: string): string {
    return `No default ${roleName} LLM is set. Set one in Settings > AI Models.`;
}
