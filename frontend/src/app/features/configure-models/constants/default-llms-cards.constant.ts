import { ModelTypes } from '@shared/models';

import { DefaultLlmsCard } from '../interfaces/default-llms-card.interface';

/** The default-model role cards of the AI Models page, in display order. */
export const DEFAULT_LLMS_CARDS: DefaultLlmsCard[] = [
    {
        id: 'agent-llm',
        field: 'agent_llm_config',
        title: 'Agent LLM',
        description:
            'Assigns the default LLM agent and ensures its operation; if necessary, the model can be customized for each agent individually.',
        selectLabel: 'Select LLM from Library',
        icon: 'agent-llm',
        configType: ModelTypes.LLM,
    },
    {
        id: 'agent-fcm-llm',
        field: 'agent_fcm_llm_config',
        title: 'Agent Function Calling LLM',
        description:
            'The Function Calling LLM handles precise tasks like tool usage and code execution, assigning a recommended model by default.',
        selectLabel: 'Select LLM from Library',
        icon: 'func-calling',
        configType: ModelTypes.LLM,
    },
    {
        id: 'flow-assistant-llm',
        field: 'flow_assistant_llm_config',
        title: 'Flow Assistant LLM',
        description: 'The Flow Assistant of a flow uses this model configuration by default to explain the flow.',
        selectLabel: 'Select LLM from Library',
        icon: 'project-manager',
        configType: ModelTypes.LLM,
    },
    {
        id: 'cdt-llm',
        field: 'cdt_llm_config',
        title: 'Classification Decision Table LLM',
        description:
            'New Classification Decision Table nodes start with this model configuration; each node can change it.',
        selectLabel: 'Select LLM from Library',
        icon: 'planning',
        configType: ModelTypes.LLM,
    },
    {
        id: 'embedding',
        field: 'embedding_config',
        title: 'Embedding Model',
        description: 'Preselected when a user creates a knowledge collection, so its documents can be searched.',
        selectLabel: 'Select embedding model from Library',
        icon: 'knowledge-embedding',
        configType: ModelTypes.EMBEDDING,
    },
];
