import { NodeStreamLlmFallbackData, NodeStreamLlmRef } from '../../../models/graph-session-message.model';

function describeLlm({ config_name, model }: NodeStreamLlmRef): string {
    return config_name ? `"${config_name}" (${model})` : model;
}

// One wording for every node whose fallback LLM answered, so agent and classification notices read the same.
export function formatLlmFallback({
    primary,
    fallback,
    error_type,
}: Pick<NodeStreamLlmFallbackData, 'primary' | 'fallback' | 'error_type'>): string {
    return `Primary LLM ${describeLlm(primary)} failed with ${error_type}. Switched to fallback ${describeLlm(fallback)}.`;
}
