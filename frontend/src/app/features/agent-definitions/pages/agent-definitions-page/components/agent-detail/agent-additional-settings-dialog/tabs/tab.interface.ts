export enum TabId {
    VOICE = 'voice',
    RAG = 'rag',
    LLM_PARAMS = 'llm_params',
    EXECUTION = 'execution',
}

export interface Tab {
    id: TabId;
    label: string;
}
