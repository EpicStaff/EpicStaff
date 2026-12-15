/** Tooltip on every per-config token price field (LLM create and edit dialogs). */
export const TOKEN_PRICE_HINT =
    "Leave empty to use the provider's published pricing. Set it for custom, self-hosted or gateway models whose price isn't known. Use a dot as the decimal separator.";

/** Tooltip on the per-config input token price field (LLM create and edit dialogs). */
export const INPUT_TOKEN_PRICE_HINT = `${TOKEN_PRICE_HINT} Cached prompt tokens are charged at this price unless the cache read/write prices below are set.`;
