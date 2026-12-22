/**
 * What an exported entity type is called in the import review and import result dialogs. Keys are the backend's
 * import/export `EntityType` values; a type missing here shows its raw name.
 */
export const ENTITY_TYPE_LABELS: Record<string, string> = {
    Agent: 'Agent (legacy)',
    AgentDefinition: 'Agent',
    AgentTag: 'Agent Tag (legacy)',
    CrewNode: 'Crew Node (legacy)',
    CrewTag: 'Project Tag (legacy)',
    CustomLibrary: 'Custom Library',
    DecisionConfig: 'Decision Model Configuration',
    ElevenLabsRealtimeConfig: 'ElevenLabs Realtime Model Configuration',
    EmbeddingConfig: 'Embedding Model Configuration',
    EmbeddingModel: 'Embedding Model',
    EmbeddingModelTag: 'Embedding Model Tag',
    Flow: 'Flow',
    GeminiRealtimeConfig: 'Gemini Realtime Model Configuration',
    GraphTag: 'Flow Tag',
    Label: 'Label',
    LLMConfig: 'AI Model Configuration',
    LLMConfigTag: 'AI Model Configuration Tag',
    LLMModel: 'AI Model',
    LLMModelTag: 'AI Model Tag',
    MCPTool: 'MCP Tool',
    OpenAIRealtimeConfig: 'OpenAI Realtime Model Configuration',
    Project: 'Project (legacy)',
    PythonCodeTool: 'Python Code Tool',
    Secret: 'Secret',
    SourceCollection: 'Knowledge Collection',
    Surface: 'Surface',
    // The name older export files give decision model configs.
    SystemOneConfig: 'System One Configuration',
    Venv: 'Virtual Environment',
    WebhookTrigger: 'Webhook Trigger',
};
