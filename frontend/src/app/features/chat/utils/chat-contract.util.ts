// What the chat service requires of a flow before a desk may run it (`contract_missing` in
// src/chat/application/orchestrators/bindings.py).
const CONTRACT_START_VARIABLES = ['chat_history', 'user_message'] as const;
const CONTRACT_END_OUTPUTS = ['reply'] as const;

/**
 * Whether a flow's start variables and end output map meet the chat contract, read as the chat service reads them: the
 * start node's Domain `{ variables: {...}, persistent_variables }` by its `variables`, a flat one as it is.
 */
export function satisfiesChatContract(
    startVariables: Record<string, unknown>,
    endOutputMap: Record<string, unknown>
): boolean {
    const declared = nestedVariables(startVariables) ?? startVariables;
    return (
        CONTRACT_START_VARIABLES.every((name) => Object.hasOwn(declared, name)) &&
        CONTRACT_END_OUTPUTS.every((name) => Object.hasOwn(endOutputMap, name))
    );
}

/**
 * The start node's `variables` is the Domain, normally `{ variables: {...}, persistent_variables: {...} }`; its
 * `variables` object, or null when it has none (a flat Domain).
 */
export function nestedVariables(domain: Record<string, unknown>): Record<string, unknown> | null {
    const variables = domain['variables'];
    return typeof variables === 'object' && variables !== null && !Array.isArray(variables)
        ? (variables as Record<string, unknown>)
        : null;
}
